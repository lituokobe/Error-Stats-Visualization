FROM python:3.11-slim

# 🇨🇳 Use Aliyun mirror for faster access in China
RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources && \
    apt-get update && apt-get install -y --no-install-recommends \
    libfreetype6 \
    libpng16-16 \
    fonts-noto-cjk \
    fonts-wqy-zenhei \
    fonts-wqy-microhei \
    fonts-dejavu-core \
    fontconfig \
    && fc-cache -fv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
# 🇨🇳 Use Aliyun PyPI mirror + increase timeout + retries for unstable networks
RUN pip install --no-cache-dir \
    --index-url https://mirrors.aliyun.com/pypi/simple/ \
    --trusted-host mirrors.aliyun.com \
    --retries 5 \
    --timeout 300 \
    -r requirements.txt

# (Uncomment below for Linux production deployments)
# RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
# USER appuser

EXPOSE 7860
# Expose port 7860 for the core service at the image level
CMD ["python", "app.py", "--host", "0.0.0.0", "--port", "7860"]