import os
import time
import uuid
import logging
import ssl
import re
from pathlib import Path
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps

import bcrypt
import jwt
from flask import Flask, request, jsonify, g, Response
from flask_cors import CORS
from flask_socketio import SocketIO, join_room, leave_room
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from prometheus_client import Counter, Gauge, Histogram, generate_latest, CONTENT_TYPE_LATEST
from dotenv import load_dotenv

load_dotenv()

APP_NAME = 'revbid-api'
JWT_SECRET = os.getenv('JWT_SECRET', 'dev-only-change-this-secret')
JWT_EXPIRES_IN = int(os.getenv('JWT_EXPIRES_IN', '3600'))
BID_RATE_LIMIT = int(os.getenv('BID_RATE_LIMIT', '30'))
CLIENT_ORIGINS = [x.strip() for x in os.getenv('CLIENT_ORIGINS', 'http://localhost:8443,http://127.0.0.1:8443,https://bike-auction-platform-phi.vercel.app').split(',') if x.strip()]

DB_HOST = os.getenv('DB_HOST', '127.0.0.1')
DB_PORT = int(os.getenv('DB_PORT', '3306'))
DB_USER = os.getenv('DB_USER', 'revbid')
DB_PASSWORD = os.getenv('DB_PASSWORD', 'revbid_local_password')
DB_NAME = os.getenv('DB_NAME', 'bike_auction')
DB_SSL = os.getenv('DB_SSL', 'true').lower() == 'true'
DB_URL = URL.create('mysql+pymysql', username=DB_USER, password=DB_PASSWORD, host=DB_HOST, port=DB_PORT, database=DB_NAME, query={'charset': 'utf8mb4'})
connect_args = {}
if DB_SSL:
    ssl_context = ssl.create_default_context()
    ca_text = os.getenv('DB_CA_CERT')
    ca_file = Path(__file__).resolve().parents[1] / 'ca.pem'
    if ca_text:
        ssl_context.load_verify_locations(cadata=ca_text.replace('\\n', '\n'))
    elif ca_file.exists():
        ssl_context.load_verify_locations(cafile=str(ca_file))
    connect_args['ssl'] = ssl_context
engine = create_engine(DB_URL, pool_pre_ping=True, pool_recycle=1800, pool_size=10, max_overflow=10, connect_args=connect_args)

logging.basicConfig(level=os.getenv('LOG_LEVEL', 'INFO'), format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(APP_NAME)

http_duration = Histogram('http_request_duration_seconds', 'HTTP request duration in seconds', ['method', 'route', 'status'], buckets=(.005,.01,.025,.05,.1,.25,.5,1,2.5,5))
bids_total = Counter('bids_total', 'Bid attempts by outcome', ['outcome'])
ws_connections = Gauge('websocket_connections', 'Open websocket connections')
scheduler_ticks = Counter('scheduler_ticks_total', 'Scheduler runs by result', ['result'])
auction_transitions = Counter('auction_transitions_total', 'Auctions moved to a new status', ['to'])

socketio = SocketIO(cors_allowed_origins=CLIENT_ORIGINS, async_mode='threading', logger=False, engineio_logger=False)
_rate_buckets = {}
_DUMMY_HASH = bcrypt.hashpw(b'not-a-real-password', bcrypt.gensalt(rounds=12))

class AppError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def iso(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    return value


def as_float(value):
    return float(value) if value is not None else None


def money_cents(value):
    return int((Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) * 100))


def parse_money(value, field, maximum=1_000_000_000):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise validation_error(field, 'Expected a valid amount.')
    if not amount.is_finite() or amount <= 0 or amount > Decimal(str(maximum)) or amount != amount.quantize(Decimal('0.01')):
        raise validation_error(field, 'Expected a positive amount with at most two decimal places.')
    return amount


def validation_error(field, message):
    return AppError(422, 'VALIDATION_ERROR', 'Please check the highlighted fields.', [{'field': field, 'message': message}])


def body_json():
    data = request.get_json(silent=True)
    if data is None and request.data and request.mimetype == 'application/json':
        raise AppError(400, 'BAD_JSON', 'Invalid JSON body')
    if not isinstance(data, dict):
        raise validation_error('body', 'Expected a JSON object.')
    return data


def required_string(data, key, minimum=1, maximum=255, trim=True):
    value = data.get(key)
    if not isinstance(value, str):
        raise validation_error(key, 'Expected a string.')
    value = value.strip() if trim else value
    if len(value) < minimum or len(value) > maximum:
        raise validation_error(key, f'Expected between {minimum} and {maximum} characters.')
    return value


def parse_id(raw):
    try:
        value = int(raw)
        if value <= 0 or str(value) != str(raw):
            raise ValueError()
        return value
    except (TypeError, ValueError):
        raise AppError(400, 'BAD_ID', 'Invalid id.')


def parse_datetime(value, field):
    if not isinstance(value, str) or not value:
        raise validation_error(field, 'Expected a valid date.')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        raise validation_error(field, 'Expected a valid date.')


def public_user(row):
    return {'id': int(row['id']), 'name': row['name'], 'email': row['email'], 'role': row['role']}


def sign_token(user):
    now = datetime.now(timezone.utc)
    return jwt.encode({'sub': str(user['id']), 'role': user['role'], 'iat': now, 'exp': now + timedelta(seconds=JWT_EXPIRES_IN)}, JWT_SECRET, algorithm='HS256')


def auth_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        header = request.headers.get('Authorization', '')
        scheme, _, token = header.partition(' ')
        if scheme != 'Bearer' or not token:
            raise AppError(401, 'UNAUTHENTICATED', 'Please sign in to continue.')
        try:
            payload = jwt.decode(token, JWT_SECRET, algorithms=['HS256'])
            g.user = {'id': int(payload['sub']), 'role': payload.get('role')}
        except Exception:
            raise AppError(401, 'INVALID_TOKEN', 'Your session has expired. Please sign in again.')
        return fn(*args, **kwargs)
    return wrapped


def admin_required(fn):
    @wraps(fn)
    @auth_required
    def wrapped(*args, **kwargs):
        if g.user.get('role') != 'admin':
            raise AppError(403, 'FORBIDDEN', 'You do not have access to this resource.')
        return fn(*args, **kwargs)
    return wrapped


def rate_limit(key, limit, window):
    now = time.time()
    bucket = _rate_buckets.setdefault(key, [])
    bucket[:] = [t for t in bucket if now - t < window]
    if len(bucket) >= limit:
        raise AppError(429, 'RATE_LIMITED', 'You are bidding too fast. Please slow down.' if key.startswith('bid:') else 'Too many attempts. Try again in a few minutes.')
    bucket.append(now)


def mask_name(name):
    parts = str(name).strip().split()
    return f'{parts[0]} {parts[-1][0]}.' if len(parts) > 1 else (parts[0] if parts else '')


def auction_dto(r):
    price = float(r['current_price'])
    inc = float(r['min_increment'])
    highest = int(r['highest_bidder_id']) if r['highest_bidder_id'] is not None else None
    return {'id': int(r['id']), 'status': r['status'], 'bike': {'id': int(r['bike_id']), 'make': r['make'], 'model': r['model'], 'year': int(r['year']), 'mileageKm': int(r['mileage_km']), 'imageUrl': r['image_url'], 'conditionNotes': r['condition_notes']}, 'startingPrice': float(r['starting_price']), 'minIncrement': inc, 'currentPrice': price, 'minNextBid': (money_cents(price) + money_cents(inc))/100 if highest else float(r['starting_price']), 'highestBidderId': highest, 'bidCount': int(r.get('bid_count') or 0), 'startsAt': iso(r['starts_at']), 'endsAt': iso(r['ends_at'])}

BASE_SELECT = '''SELECT a.*, b.make, b.model, b.year, b.mileage_km, b.image_url, b.condition_notes,
 (SELECT COUNT(*) FROM bids WHERE auction_id=a.id) AS bid_count
 FROM auctions a JOIN bikes b ON b.id=a.bike_id'''


def emit_status(auction_id, status):
    payload = {'auctionId': int(auction_id), 'status': status}
    socketio.emit('auction:status', payload, to=f'auction:{auction_id}')
    socketio.emit('auction:status', payload, to='lobby')


def create_app():
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 100 * 1024
    CORS(app, origins=CLIENT_ORIGINS, supports_credentials=True)
    socketio.init_app(app, cors_allowed_origins=CLIENT_ORIGINS, async_mode='threading')

    @app.before_request
    def before():
        g.request_id = request.headers.get('X-Request-Id') or str(uuid.uuid4())
        g.started = time.perf_counter()

    @app.after_request
    def after(response):
        response.headers['X-Request-Id'] = getattr(g, 'request_id', '')
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        origin = request.headers.get('Origin')
        if origin in CLIENT_ORIGINS:
            response.headers['Access-Control-Allow-Credentials'] = 'true'
        if request.path != '/metrics' and hasattr(g, 'started'):
            route = request.url_rule.rule if request.url_rule else 'unmatched'
            http_duration.labels(request.method, route, str(response.status_code)).observe(time.perf_counter()-g.started)
        return response

    @app.errorhandler(AppError)
    def handle_app_error(err):
        payload = {'error': {'code': err.code, 'message': err.message, 'requestId': getattr(g, 'request_id', None)}}
        if err.details is not None:
            payload['error']['details'] = err.details
        return jsonify(payload), err.status

    @app.errorhandler(IntegrityError)
    def handle_integrity(err):
        logger.warning('database integrity error: %s', str(err.orig))
        return jsonify({'error': {'code': 'CONFLICT', 'message': 'The requested record conflicts with existing data.'}}), 409

    @app.errorhandler(OperationalError)
    @app.errorhandler(SQLAlchemyError)
    def handle_db_error(err):
        logger.exception('database operation failed')
        return jsonify({'error': {'code': 'DATABASE_UNAVAILABLE', 'message': 'The database is temporarily unavailable. Please try again shortly.', 'requestId': getattr(g, 'request_id', None)}}), 503

    @app.errorhandler(404)
    def not_found(_err):
        return jsonify({'error': {'code': 'NOT_FOUND', 'message': f'Route {request.method} {request.path} not found', 'requestId': getattr(g, 'request_id', None)}}), 404

    @app.errorhandler(Exception)
    def unexpected(err):
        logger.exception('unhandled request error')
        return jsonify({'error': {'code': 'INTERNAL', 'message': 'Something went wrong. Please try again.', 'requestId': getattr(g, 'request_id', None)}}), 500

    @app.get('/')
    def root():
        return jsonify({'name': 'RevBid API', 'status': 'running'})

    @app.get('/health')
    def health():
        try:
            with engine.connect() as conn:
                conn.execute(text('SELECT 1'))
            return jsonify({'status': 'ok', 'db': 'up'})
        except Exception:
            return jsonify({'status': 'degraded', 'db': 'down'}), 503

    @app.get('/metrics')
    def metrics():
        token = os.getenv('METRICS_TOKEN')
        if token and request.headers.get('Authorization') != f'Bearer {token}':
            return jsonify({'error': {'code': 'UNAUTHENTICATED', 'message': 'Metrics token required.'}}), 401
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)

    @app.post('/api/auth/register')
    def register():
        rate_limit(f'auth:{request.remote_addr}', 30, 900)
        d = body_json()
        name = required_string(d, 'name', 2, 100)
        email = required_string(d, 'email', 3, 255).lower()
        password = required_string(d, 'password', 8, 72, trim=False)
        if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
            raise validation_error('email', 'Invalid email address.')
        pw_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()
        try:
            with engine.begin() as conn:
                result = conn.execute(text('INSERT INTO users (email,password_hash,name) VALUES (:email,:pw,:name)'), {'email': email, 'pw': pw_hash, 'name': name})
                user = {'id': result.lastrowid, 'name': name, 'email': email, 'role': 'user'}
        except IntegrityError:
            raise AppError(409, 'EMAIL_TAKEN', 'An account with this email already exists.')
        return jsonify({'user': public_user(user), 'token': sign_token(user)}), 201

    @app.post('/api/auth/login')
    def login():
        rate_limit(f'auth:{request.remote_addr}', 30, 900)
        d = body_json()
        email = required_string(d, 'email', 3, 255).lower()
        if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
            raise validation_error('email', 'Invalid email address.')
        password = required_string(d, 'password', 1, 72, trim=False)
        with engine.connect() as conn:
            row = conn.execute(text('SELECT * FROM users WHERE email=:email'), {'email': email}).mappings().first()
        try:
            ok = bcrypt.checkpw(password.encode(), row['password_hash'].encode()) if row else bcrypt.checkpw(password.encode(), _DUMMY_HASH)
        except ValueError:
            ok = False
        if not row or not ok:
            raise AppError(401, 'INVALID_CREDENTIALS', 'That email or password does not look right.')
        user = public_user(row)
        return jsonify({'user': user, 'token': sign_token(user)})

    @app.get('/api/auth/me')
    @auth_required
    def me():
        with engine.connect() as conn:
            row = conn.execute(text('SELECT id,name,email,role FROM users WHERE id=:id'), {'id': g.user['id']}).mappings().first()
        if not row:
            raise AppError(401, 'INVALID_TOKEN', 'Account no longer exists.')
        return jsonify({'user': public_user(row)})

    @app.get('/api/bikes')
    @admin_required
    def list_bikes():
        with engine.connect() as conn:
            rows = conn.execute(text('SELECT id,make,model,year,mileage_km AS mileageKm,image_url AS imageUrl FROM bikes ORDER BY id DESC')).mappings().all()
        return jsonify({'bikes': [{**dict(r), 'id': int(r['id']), 'year': int(r['year']), 'mileageKm': int(r['mileageKm'])} for r in rows]})

    @app.post('/api/bikes')
    @admin_required
    def create_bike():
        d = body_json()
        make = required_string(d, 'make', 2, 80)
        model = required_string(d, 'model', 1, 80)
        try:
            year_raw, mileage_raw = float(d.get('year')), float(d.get('mileageKm'))
            if not year_raw.is_integer() or not mileage_raw.is_integer():
                raise ValueError()
            year, mileage = int(year_raw), int(mileage_raw)
        except (TypeError, ValueError):
            raise validation_error('year', 'Year and mileage must be integers.')
        if year < 1980 or year > datetime.now().year + 1: raise validation_error('year', 'Year is outside the allowed range.')
        if mileage < 0 or mileage > 500000: raise validation_error('mileageKm', 'Mileage is outside the allowed range.')
        notes = d.get('conditionNotes')
        image = d.get('imageUrl')
        if notes is not None and (not isinstance(notes, str) or len(notes.strip()) > 2000): raise validation_error('conditionNotes', 'Condition notes are too long.')
        if image is not None and (not isinstance(image, str) or len(image) > 500 or not image.startswith(('http://','https://'))): raise validation_error('imageUrl', 'Expected a valid image URL.')
        with engine.begin() as conn:
            result = conn.execute(text('INSERT INTO bikes (make,model,year,mileage_km,condition_notes,image_url) VALUES (:make,:model,:year,:km,:notes,:image)'), {'make':make,'model':model,'year':year,'km':mileage,'notes':notes.strip() if notes else None,'image':image})
        return jsonify({'id': result.lastrowid, 'make':make,'model':model,'year':year,'mileageKm':mileage,'conditionNotes':notes,'imageUrl':image}), 201

    @app.get('/api/auctions')
    def list_auctions():
        status = request.args.get('status', 'live')
        sort = request.args.get('sort', 'ending_soon')
        if status not in ('live','upcoming','ended'): raise validation_error('status', 'Invalid status.')
        if sort not in ('ending_soon','price_asc','price_desc'): raise validation_error('sort', 'Invalid sort order.')
        db_status = {'live':'live','upcoming':'scheduled','ended':'ended'}[status]
        order = 'a.ends_at DESC' if status == 'ended' else {'ending_soon':'a.ends_at ASC','price_asc':'a.current_price ASC','price_desc':'a.current_price DESC'}[sort]
        with engine.connect() as conn:
            rows = conn.execute(text(f'{BASE_SELECT} WHERE a.status=:status ORDER BY {order} LIMIT 100'), {'status':db_status}).mappings().all()
            counts = conn.execute(text('SELECT status,COUNT(*) AS c FROM auctions GROUP BY status')).mappings().all()
            now = conn.execute(text('SELECT UTC_TIMESTAMP() AS now')).mappings().first()['now']
        by_status = {r['status']: int(r['c']) for r in counts}
        return jsonify({'serverTime':iso(now),'counts':{'live':by_status.get('live',0),'upcoming':by_status.get('scheduled',0),'ended':by_status.get('ended',0)},'auctions':[auction_dto(r) for r in rows]})

    @app.get('/api/auctions/<id>')
    def get_auction(id):
        auction_id = parse_id(id)
        with engine.connect() as conn:
            row = conn.execute(text(f'{BASE_SELECT} WHERE a.id=:id'), {'id':auction_id}).mappings().first()
            if not row: raise AppError(404, 'AUCTION_NOT_FOUND', 'Auction not found.')
            bids = conn.execute(text('''SELECT bd.id,bd.amount,bd.created_at,bd.user_id,u.name FROM bids bd JOIN users u ON u.id=bd.user_id WHERE bd.auction_id=:id ORDER BY bd.amount DESC LIMIT 20'''), {'id':auction_id}).mappings().all()
            now = conn.execute(text('SELECT UTC_TIMESTAMP() AS now')).mappings().first()['now']
        return jsonify({'serverTime':iso(now),'auction':auction_dto(row),'bids':[{'id':int(b['id']),'userId':int(b['user_id']),'bidder':mask_name(b['name']),'amount':float(b['amount']),'createdAt':iso(b['created_at'])} for b in bids]})

    @app.post('/api/auctions/<id>/bids')
    @auth_required
    def bid(id):
        auction_id = parse_id(id)
        rate_limit(f"bid:{g.user['id']}", BID_RATE_LIMIT, 60)
        d = body_json()
        amount = parse_money(d.get('amount'), 'amount')
        request_id = d.get('requestId')
        try: uuid.UUID(str(request_id))
        except (ValueError, TypeError, AttributeError): raise validation_error('requestId', 'Expected a UUID.')
        try:
            result = place_bid(auction_id, g.user['id'], amount, str(request_id))
        except IntegrityError as err:
            if getattr(getattr(err, 'orig', None), 'args', [None])[0] == 1062:
                raise AppError(409, 'DUPLICATE_REQUEST', 'This bid was already submitted.')
            raise
        bids_total.labels('duplicate' if result['duplicate'] else 'accepted').inc()
        if not result['duplicate']:
            try: broadcast_bid(result, g.user['id'])
            except Exception: logger.exception('realtime publish failed')
        return jsonify(result), 200 if result['duplicate'] else 201

    @app.post('/api/auctions')
    @admin_required
    def create_auction():
        d = body_json()
        try:
            bike_raw = float(d.get('bikeId'))
            if not bike_raw.is_integer(): raise ValueError()
            bike_id = int(bike_raw)
        except (ValueError, TypeError): raise validation_error('bikeId', 'Expected a positive integer.')
        if bike_id <= 0: raise validation_error('bikeId', 'Expected a positive integer.')
        starting = parse_money(d.get('startingPrice'), 'startingPrice', 100000000)
        increment = parse_money(d.get('minIncrement', 500), 'minIncrement', 10000000)
        starts, ends = parse_datetime(d.get('startsAt'), 'startsAt'), parse_datetime(d.get('endsAt'), 'endsAt')
        if ends <= starts: raise validation_error('endsAt', 'End time must be after the start time')
        with engine.begin() as conn:
            bike = conn.execute(text('SELECT id FROM bikes WHERE id=:id'), {'id':bike_id}).first()
            if not bike: raise AppError(404, 'BIKE_NOT_FOUND', 'That bike does not exist.')
            result = conn.execute(text("INSERT INTO auctions (bike_id,starting_price,min_increment,current_price,status,starts_at,ends_at) VALUES (:bike,:start,:inc,:start,'scheduled',:starts,:ends)"), {'bike':bike_id,'start':starting,'inc':increment,'starts':starts,'ends':ends})
        return jsonify({'id':result.lastrowid}), 201

    @app.patch('/api/auctions/<id>/cancel')
    @admin_required
    def cancel_auction(id):
        auction_id = parse_id(id)
        with engine.begin() as conn:
            result = conn.execute(text("UPDATE auctions SET status='cancelled' WHERE id=:id AND status IN ('scheduled','live')"), {'id':auction_id})
        if result.rowcount == 0: raise AppError(409, 'CANNOT_CANCEL', 'Only scheduled or live auctions can be cancelled.')
        emit_status(auction_id, 'cancelled')
        return jsonify({'id':auction_id,'status':'cancelled'})

    @app.get('/api/admin/stats')
    @admin_required
    def admin_stats():
        with engine.connect() as conn:
            s = conn.execute(text('''SELECT (SELECT COUNT(*) FROM auctions WHERE status='live') AS liveAuctions,(SELECT COUNT(*) FROM auctions WHERE status='scheduled') AS scheduledAuctions,(SELECT COUNT(*) FROM bids WHERE created_at>=UTC_DATE()) AS bidsToday,(SELECT COUNT(*) FROM bids) AS totalBids,(SELECT COUNT(*) FROM users) AS users,(SELECT COUNT(*) FROM auctions WHERE status='ended' AND highest_bidder_id IS NOT NULL) AS soldCount,(SELECT COALESCE(SUM(current_price),0) FROM auctions WHERE status='ended' AND highest_bidder_id IS NOT NULL) AS salesValue''')).mappings().first()
        return jsonify({k: float(v) if k=='salesValue' else int(v) for k,v in s.items()})

    @app.get('/api/admin/auctions')
    @admin_required
    def admin_auctions():
        with engine.connect() as conn:
            rows = conn.execute(text('''SELECT a.id,a.status,a.starting_price,a.current_price,a.highest_bidder_id,a.starts_at,a.ends_at,b.make,b.model,b.image_url,(SELECT COUNT(*) FROM bids WHERE auction_id=a.id) AS bid_count FROM auctions a JOIN bikes b ON b.id=a.bike_id ORDER BY a.id DESC LIMIT 100''')).mappings().all()
        return jsonify({'auctions':[{'id':int(r['id']),'status':r['status'],'bike':{'make':r['make'],'model':r['model'],'imageUrl':r['image_url']},'startingPrice':float(r['starting_price']),'currentPrice':float(r['current_price']),'highestBidderId':int(r['highest_bidder_id']) if r['highest_bidder_id'] else None,'bidCount':int(r['bid_count']),'startsAt':iso(r['starts_at']),'endsAt':iso(r['ends_at'])} for r in rows]})

    return app


def place_bid(auction_id, user_id, amount, request_id):
    amount_cents = money_cents(amount)
    with engine.begin() as conn:
        a = conn.execute(text('''SELECT id,status,starting_price,min_increment,current_price,highest_bidder_id,starts_at,ends_at,(status IN ('scheduled','live') AND starts_at<=UTC_TIMESTAMP() AND ends_at>UTC_TIMESTAMP()) AS is_open FROM auctions WHERE id=:id FOR UPDATE'''), {'id':auction_id}).mappings().first()
        if not a: raise AppError(404, 'AUCTION_NOT_FOUND', 'Auction not found.')
        dup = conn.execute(text('SELECT id,response_json FROM bids WHERE user_id=:uid AND request_id=:rid'), {'uid':user_id,'rid':request_id}).mappings().first()
        if dup:
            original = dup['response_json']
            if isinstance(original, str):
                import json; original=json.loads(original)
            if original:
                return {**original,'duplicate':True}
            return shape_bid(a, {'duplicate':True,'bidId':int(dup['id'])})
        if not a['is_open']: raise AppError(409, 'AUCTION_NOT_LIVE', 'This auction is not accepting bids.')
        if a['highest_bidder_id'] is not None and int(a['highest_bidder_id']) == user_id:
            raise AppError(409, 'ALREADY_HIGHEST_BIDDER', 'You are already the highest bidder.')
        min_cents = money_cents(a['current_price']) + money_cents(a['min_increment']) if a['highest_bidder_id'] else money_cents(a['starting_price'])
        if amount_cents < min_cents:
            minimum = min_cents/100
            raise AppError(422, 'BID_TOO_LOW', f"Your bid must be at least ₹{minimum:,.0f}.", {'minNextBid':minimum})
        ins = conn.execute(text('INSERT INTO bids (auction_id,user_id,amount,request_id) VALUES (:auction,:user,:amount,:request)'), {'auction':auction_id,'user':user_id,'amount':Decimal(amount_cents)/100,'request':request_id})
        conn.execute(text('''UPDATE auctions SET current_price=:amount,highest_bidder_id=:user,status='live',version=version+1,ends_at=IF(ends_at<=DATE_ADD(UTC_TIMESTAMP(),INTERVAL 30 SECOND),DATE_ADD(ends_at,INTERVAL 30 SECOND),ends_at) WHERE id=:id'''), {'amount':Decimal(amount_cents)/100,'user':user_id,'id':auction_id})
        after = conn.execute(text('SELECT * FROM auctions WHERE id=:id'), {'id':auction_id}).mappings().first()
        extended = after['ends_at'] > a['ends_at']
        result = shape_bid(after, {'duplicate':False,'bidId':int(ins.lastrowid),'extended':bool(extended),'previousHighestBidderId':int(a['highest_bidder_id']) if a['highest_bidder_id'] else None})
        import json
        conn.execute(text('UPDATE bids SET response_json=:response WHERE id=:id'), {'response':json.dumps(result),'id':ins.lastrowid})
    return result


def shape_bid(row, extra=None):
    price=float(row['current_price']); inc=float(row['min_increment']); highest=int(row['highest_bidder_id']) if row['highest_bidder_id'] else None
    result={'auctionId':int(row['id']),'currentPrice':price,'minNextBid':(money_cents(price)+money_cents(inc))/100 if highest else float(row['starting_price']),'highestBidderId':highest,'endsAt':iso(row['ends_at']),'status':row['status']}
    if extra: result.update(extra)
    return result


def broadcast_bid(result, user_id):
    with engine.connect() as conn:
        row = conn.execute(text('''SELECT b.created_at,UTC_TIMESTAMP() AS now,(SELECT COUNT(*) FROM bids WHERE auction_id=:auction) AS n,(SELECT name FROM users WHERE id=:user) AS name FROM bids b WHERE b.id=:bid'''), {'auction':result['auctionId'],'user':user_id,'bid':result['bidId']}).mappings().first()
    if not row: return
    base={'auctionId':result['auctionId'],'currentPrice':result['currentPrice'],'minNextBid':result['minNextBid'],'highestBidderId':result['highestBidderId'],'bidCount':int(row['n']),'endsAt':result['endsAt'],'status':result['status'],'serverTime':iso(row['now'])}
    socketio.emit('bid:placed',{**base,'extended':bool(result.get('extended')),'previousHighestBidderId':result.get('previousHighestBidderId'),'bid':{'id':result['bidId'],'userId':user_id,'bidder':mask_name(row['name']),'amount':result['currentPrice'],'createdAt':iso(row['created_at'])}},to=f"auction:{result['auctionId']}")
    socketio.emit('auction:updated',base,to='lobby')


def scheduler_tick():
    with engine.begin() as conn:
        start_ids = [int(r[0]) for r in conn.execute(text("SELECT id FROM auctions WHERE status='scheduled' AND starts_at<=UTC_TIMESTAMP() AND ends_at>UTC_TIMESTAMP()" )).all()]
        if start_ids:
            conn.execute(text("UPDATE auctions SET status='live' WHERE status='scheduled' AND starts_at<=UTC_TIMESTAMP() AND ends_at>UTC_TIMESTAMP()"))
        end_ids = [int(r[0]) for r in conn.execute(text("SELECT id FROM auctions WHERE status IN ('scheduled','live') AND ends_at<=UTC_TIMESTAMP()" )).all()]
        if end_ids:
            conn.execute(text("UPDATE auctions SET status='ended' WHERE status IN ('scheduled','live') AND ends_at<=UTC_TIMESTAMP()"))
    for aid in start_ids:
        emit_status(aid,'live'); auction_transitions.labels('live').inc()
    for aid in end_ids:
        emit_status(aid,'ended'); auction_transitions.labels('ended').inc()
    return len(start_ids)+len(end_ids)


@socketio.on('connect')
def socket_connect():
    ws_connections.inc()

@socketio.on('disconnect')
def socket_disconnect():
    ws_connections.dec()

@socketio.on('lobby:join')
def lobby_join():
    join_room('lobby')

@socketio.on('auction:join')
def auction_join(payload):
    try: auction_id=int((payload or {}).get('auctionId'))
    except (TypeError,ValueError): return
    if auction_id <= 0: return
    from flask_socketio import rooms
    for room in rooms():
        if room.startswith('auction:'): leave_room(room)
    join_room(f'auction:{auction_id}')

@socketio.on('auction:leave')
def auction_leave():
    from flask_socketio import rooms
    for room in rooms():
        if room.startswith('auction:'): leave_room(room)


def start_scheduler():
    def loop():
        while True:
            try:
                scheduler_tick(); scheduler_ticks.labels('ok').inc()
            except Exception:
                scheduler_ticks.labels('error').inc(); logger.exception('scheduler tick failed')
            socketio.sleep(2)
    socketio.start_background_task(loop)
