"""Where Vercel starts. Everywhere else, uvicorn calls create_app itself."""

from app.main import create_app

app = create_app()
