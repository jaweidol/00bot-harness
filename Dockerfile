FROM python:3.12-slim

WORKDIR /app
COPY . /app

RUN chmod +x /app/install.sh /app/runtime/harness.py /app/runtime/autopilot.py /app/runtime/web_ui.py /app/runtime/mcp_server.py && \
    python3 /app/runtime/harness.py init

EXPOSE 8765

# Binds all interfaces inside the container; every API call still needs the UI token
# (ZEROBOT_UI_TOKEN, or the #token= URL printed at startup).
CMD ["python3", "/app/runtime/web_ui.py", "--host", "0.0.0.0", "--port", "8765"]
