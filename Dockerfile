FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt constraints.txt ./
RUN pip install -r requirements.txt -c constraints.txt

COPY jettae ./jettae
COPY data ./data

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000

CMD ["python", "-m", "jettae.server"]
