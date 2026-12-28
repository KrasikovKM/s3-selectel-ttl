FROM alpine:3.24

RUN apk upgrade --no-cache && apk add --no-cache ca-certificates python3 openssl

COPY sync.py /opt/ssl-renewer/
USER nobody

ENTRYPOINT ["python3", "-u", "/opt/ssl-renewer/sync.py"]
