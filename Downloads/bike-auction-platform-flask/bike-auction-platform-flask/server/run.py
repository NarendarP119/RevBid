import os
from app import create_app, socketio, start_scheduler

app = create_app()

if __name__ == '__main__':
    start_scheduler()
    socketio.run(app, host='0.0.0.0', port=int(os.getenv('PORT', '4000')), debug=os.getenv('FLASK_DEBUG', 'false').lower() == 'true', allow_unsafe_werkzeug=True)
