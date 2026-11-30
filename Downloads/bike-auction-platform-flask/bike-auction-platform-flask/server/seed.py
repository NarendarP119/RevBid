import os
import bcrypt
from sqlalchemy import text
from app import engine

admin_password = os.getenv('ADMIN_SEED_PASSWORD')
if not admin_password:
    raise SystemExit('Set ADMIN_SEED_PASSWORD before running seed.py')
users = [
    ('RevBid Admin','admin@revbid.com',admin_password,'admin'),
    ('Demo Bidder','demo@revbid.com','Demo@12345','user'),
]
with engine.begin() as conn:
    for name,email,password,role in users:
        hashed = bcrypt.hashpw(password.encode(),bcrypt.gensalt(rounds=12)).decode()
        conn.execute(text('''INSERT INTO users (email,password_hash,name,role) VALUES (:email,:hash,:name,:role)
        ON DUPLICATE KEY UPDATE password_hash=VALUES(password_hash),name=VALUES(name),role=VALUES(role)'''), {'email':email,'hash':hashed,'name':name,'role':role})
        print(f'Seeded {role}: {email}')
