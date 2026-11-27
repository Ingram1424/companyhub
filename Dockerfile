FROM python:3.11-slim

WORKDIR /app

# Install Python requirements (PostgreSQL driver)
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt

# Copy all project files
COPY . /app

# Environment configuration
ENV PORT=8000
ENV PYTHONUNBUFFERED=1

EXPOSE 8000

CMD ["python3", "server.py"]
