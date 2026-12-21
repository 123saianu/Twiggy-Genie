FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m twiggy && mkdir /state && chown twiggy /state
COPY *.py ./
COPY static static
COPY data data
ENV TWIGGY_DB=/state/twiggy.db PYTHONDONTWRITEBYTECODE=1 PORT=8000
USER twiggy
EXPOSE 8000
CMD ["sh","-c","exec uvicorn app:app --host 0.0.0.0 --port $PORT"]
