# Gmail Cleaner — giao diện web (Flask)
FROM python:3.12-slim-bookworm

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FLASK_HOST=0.0.0.0 \
    PORT=8754 \
    DISABLE_BROWSER_OPEN=1 \
    MAIL_CONTROL_DATA_DIR=/data

RUN pip install --no-cache-dir --upgrade pip

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY mail_control/ ./mail_control/
COPY gmail_web.py gmail_cleaner.py ./
COPY templates/ ./templates/

EXPOSE 8754

CMD ["python", "gmail_web.py"]
