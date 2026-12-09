from bson import ObjectId
from bson.errors import InvalidId
from django.db import connection, transaction as django_transaction


def is_mongodb() -> bool:
    """Return True when the active default database uses django-mongodb-backend."""
    return connection.vendor == 'mongodb'


def atomic_transaction():
    """Return a MongoDB replica-set transaction context when using MongoDB, or Django atomic otherwise."""
    if is_mongodb():
        from django_mongodb_backend.transaction import atomic as mongo_atomic

        return mongo_atomic()
    return django_transaction.atomic()


def parse_pk(raw_value):
    """Parse a string/ObjectId primary key cleanly, returning None if invalid."""
    if raw_value is None:
        return None
    if isinstance(raw_value, ObjectId):
        return raw_value
    text = str(raw_value).strip()
    if not text:
        return None
    if is_mongodb():
        try:
            return ObjectId(text)
        except InvalidId:
            return None
    if text.isdigit():
        return int(text)
    return None
