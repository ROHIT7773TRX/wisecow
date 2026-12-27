FROM ubuntu:22.04

LABEL org.opencontainers.image.title="wisecow" \
      org.opencontainers.image.description="Cow wisdom web server containerized for Kubernetes with TLS" \
      org.opencontainers.image.source="https://github.com/ROHIT7773TRX/wisecow"

ENV DEBIAN_FRONTEND=noninteractive \
    PATH="/usr/games:${PATH}" \
    SRVPORT=4499

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        fortune-mod \
        fortunes-min \
        cowsay \
        netcat-openbsd && \
    rm -rf /var/lib/apt/lists/* && \
    fortune >/dev/null && \
    cowsay "ready" >/dev/null && \
    groupadd --gid 1000 wisecow && \
    useradd --uid 1000 --gid 1000 --create-home --shell /bin/bash wisecow && \
    mkdir -p /app && \
    chown wisecow:wisecow /app

WORKDIR /app

COPY --chown=wisecow:wisecow wisecow.sh /app/wisecow.sh
RUN sed -i 's/\r$//' /app/wisecow.sh && chmod +x /app/wisecow.sh

USER wisecow

EXPOSE 4499

CMD ["/app/wisecow.sh"]
