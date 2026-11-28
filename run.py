"""Entry point:  python run.py"""
from app import create_app, socketio


app = create_app()

if __name__ == "__main__":
    if app.config["APP_ENV"] == "production":
        raise SystemExit("Do not use Flask's development server in production; serve run:app with a WSGI server.")
    socketio.run(app, debug=True)
