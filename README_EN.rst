Crown IoTDB Adapter
===================

Crown provides a Python ORM-style interface for Apache IoTDB through REST v2
and the Tree data model. A model maps to one device, ordinary fields map to
measurements, and a primary key maps to the timestamp.

Requirements
------------

* Python 3 or newer
* An IoTDB server with REST v2 enabled

Install the project and its dependencies from this checkout:

.. code-block:: console

    python -m pip install -e .

Quickstart
----------

.. code-block:: python

    from crown import IoTDBDatabase, Model, FloatField, PrimaryKeyField

    db = IoTDBDatabase(
        'root.sg', host='127.0.0.1', port=18080,
        user='root', passwd='root', timeout=10,
        timestamp_precision='ms', row_limit=-1,
    )

    class Sensor(Model):
        temperature = FloatField()
        ts = PrimaryKeyField()

        class Meta:
            database = db
            db_table = 'sensor1'

    db.connect()
    Sensor.create_table(safe=True)
    Sensor.insert(temperature=21.5)
    latest = Sensor.select().desc().one()

Requests use HTTP Basic authentication. Queries are sent to
``POST /rest/v2/query``; writes and DDL use ``POST /rest/v2/nonQuery``.
Parameters are escaped by the adapter. Python ``datetime`` values and primary
key time strings are converted to Unix timestamps in UTC.

Configuration and limits
------------------------

The database argument is a Tree path such as ``root.sg``. Set
``timestamp_precision`` to match the server (``ms``, ``us``, or ``ns``; default
``ms``). ``row_limit`` defaults to ``-1``, which adds no client-side row limit.
Each REST write is committed immediately by the server; ``commit`` and
``rollback`` cannot undo a completed write. This adapter does not implement
the Table model or transactions spanning multiple REST requests.

Tests use mocked HTTP responses and do not verify connectivity to a live server.
