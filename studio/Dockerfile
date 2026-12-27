FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 STARK_WORKSPACE=/data/projects
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglib2.0-0 libxrender1 libxext6 libsm6 libgomp1 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 stark && useradd --uid 10001 --gid stark --create-home stark \
    && install -d -o stark -g stark /data/projects
WORKDIR /app
COPY pyproject.toml ./
COPY stark_studio ./stark_studio
RUN python -m pip install --no-cache-dir .
USER stark:stark
EXPOSE 8040
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8040/', timeout=3).close()"
CMD ["stark-studio", "serve", "--host", "0.0.0.0", "--port", "8040"]
