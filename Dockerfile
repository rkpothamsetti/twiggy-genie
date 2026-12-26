FROM python:3.13-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --create-home twiggy
USER twiggy
EXPOSE 8000
# Update the tables, load the dataset if the database is empty, then start the server.
CMD ["sh", "-c", "alembic upgrade head && python -m scripts.load_data && exec uvicorn --factory app.main:create_app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --timeout-keep-alive 65"]
