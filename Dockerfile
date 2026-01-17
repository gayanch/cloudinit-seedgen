FROM python:3.14-alpine

ENV WSGI_PROCESSES=1

#OS dependencies
RUN apk update \
    && apk add --no-cache cdrkit \
    && adduser -D appuser

WORKDIR /app

COPY requirements.txt .
RUN pip3 install --no-cache-dir --root-user-action=ignore -r requirements.txt

COPY . .

EXPOSE 5000

USER appuser

CMD ["sh", "-c", "exec gunicorn -w $WSGI_PROCESSES -b 0.0.0.0:5000 wsgi:app"]
