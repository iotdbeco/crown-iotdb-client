import datetime
import os
import uuid

import pytest
import requests

from crown import FloatField, IoTDBDatabase, Model, NCharField, PrimaryKeyField
from crown.eng_iotdbrest import Connection, IoTDBError, IoTDBRest
from crown.query import InsertQuery, Param


class FakeResponse(object):
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.reason = "test response"
        self.ok = status_code < 400

    def json(self):
        return self.payload


@pytest.mark.skipif(not os.getenv('IOTDB_TEST_REST_PORT'), reason='requires an isolated IoTDB REST service')
def test_live_crown_model():
    db = IoTDBDatabase('root.crown_' + uuid.uuid4().hex, host='127.0.0.1',
                       port=int(os.environ['IOTDB_TEST_REST_PORT']), user=os.environ['IOTDB_TEST_USER'],
                       passwd=os.environ['IOTDB_TEST_PASSWORD'])

    class Sensor(Model):
        temperature = FloatField()
        note = NCharField()

        class Meta:
            database = db
            db_table = 'sensor'

    try:
        assert db.create_database(safe=True)
        assert db.create_database(safe=True)
        assert Sensor.create_table(safe=True)
        assert Sensor.insert(temperature=42.5, note='crown')
        row = Sensor.select().one()
        assert row.temperature == 42.5 and row.note == 'crown'
    finally:
        try:
            db.drop_database(safe=True)
        finally:
            db.close()


class FakeSession(object):
    def __init__(self, responses=None, exception=None):
        self.responses = list(responses or [])
        self.exception = exception
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.exception:
            raise self.exception
        return self.responses.pop(0)

    def close(self):
        pass


def test_rest_v2_endpoint_auth_and_connection_options():
    session = FakeSession([FakeResponse({"code": 200, "column_names": [], "data_types": [],
                                         "timestamps": [], "values": []})])
    conn = IoTDBRest().connect("root.sg", host="iotdb.local", port=18081,
                               user="reader", passwd="secret", timeout=3,
                               verify=False, https=True, row_limit=250, session=session)

    conn.execute_sql("SELECT 1")

    url, options = session.calls[0]
    assert url == "https://iotdb.local:18081/rest/v2/query"
    assert options["json"] == {"sql": "SELECT 1", "row_limit": 250}
    assert options["auth"] == ("reader", "secret")
    assert options["timeout"] == 3
    assert options["verify"] is False
    assert options["headers"]["Content-Type"] == "application/json"


def test_cursor_interpolates_parameters_and_uses_non_query_endpoint():
    session = FakeSession([FakeResponse({"code": 200, "message": "Execute successfully"})])
    conn = IoTDBRest().connect("root.sg", session=session)
    cursor = conn.cursor()

    cursor.execute(
        "INSERT INTO root.sg.d(time, txt, enabled, missing) VALUES ({}, {}, {}, {})",
        (datetime.datetime(1970, 1, 1), "O'Reilly\\sensor", True, None),
    )

    url, options = session.calls[0]
    assert url.endswith("/rest/v2/nonQuery")
    assert options["json"]["sql"] == (
        "INSERT INTO root.sg.d(time, txt, enabled, missing) VALUES "
        "(0, 'O\\'Reilly\\\\sensor', true, NULL)"
    )
    assert cursor == [[0]]
    assert cursor.rowcount == 0


def test_cursor_maps_tree_query_columns_and_timestamp_values():
    payload = {
        "code": 200,
        "column_names": ["Time", "root.sg.d.temperature", "root.sg.d.note"],
        "data_types": ["TIMESTAMP", "FLOAT", "TEXT"],
        "timestamps": [0, 1000],
        "values": [[21.5, None], ["null", "ok"]],
    }
    session = FakeSession([FakeResponse(payload)])
    cursor = IoTDBRest().connect("root.sg", session=session).cursor()

    cursor.execute("SELECT temperature, note FROM root.sg.d", time_column="ts",
                   device_path="root.sg.d")

    assert cursor.head == ["ts", "temperature", "note"]
    assert cursor.data == [
        [datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc), 21.5, "null"],
        [datetime.datetime(1970, 1, 1, 0, 0, 1, tzinfo=datetime.timezone.utc), None, "ok"],
    ]
    assert cursor.rowcount == 2


def test_cursor_adds_separate_timestamp_when_time_is_not_a_named_column():
    session = FakeSession([FakeResponse({
        "code": 200,
        "column_names": ["event_ts", "root.sg.d.temperature"],
        "data_types": ["TIMESTAMP", "FLOAT"],
        "timestamps": [500000],
        "values": [[18.0]],
    })])
    cursor = IoTDBRest().connect("root.sg", timestamp_precision="us",
                                 session=session).cursor()

    cursor.execute("SELECT temperature FROM root.sg.d", time_column="event_ts",
                   device_path="root.sg.d")

    assert cursor.head == ["event_ts", "temperature"]
    assert cursor.data[0][0] == datetime.datetime.fromtimestamp(
        0.5, tz=datetime.timezone.utc)


def test_datetime_parameters_respect_configured_timestamp_precision():
    session = FakeSession([FakeResponse({"code": 200, "message": "Execute successfully"})])
    conn = IoTDBRest().connect("root.sg", timestamp_precision="ns", session=session)
    conn.cursor().execute(
        "INSERT INTO root.sg.d(time, value) VALUES ({}, {})",
        (datetime.datetime(1970, 1, 1, 0, 0, 1), 1),
    )

    assert session.calls[0][1]["json"]["sql"].endswith("VALUES (1000000000, 1)")
    with pytest.raises(ValueError, match="timestamp_precision"):
        IoTDBRest().connect("root.sg", timestamp_precision="seconds", session=session)


def test_server_and_http_errors_are_reported():
    session = FakeSession([FakeResponse({"code": 507, "message": "storage is full"})])
    cursor = IoTDBRest().connect("root.sg", session=session).cursor()
    with pytest.raises(IoTDBError, match="storage is full") as exc:
        cursor.execute("INSERT INTO root.sg.d(time, v) VALUES (1, 2)")
    assert exc.value.code == 507
    assert cursor.err_code == 507

    session = FakeSession([FakeResponse({"code": 401, "message": "unauthorized"}, 401)])
    with pytest.raises(IoTDBError) as exc:
        IoTDBRest().connect("root.sg", session=session).execute_sql("SHOW DATABASES")
    assert exc.value.status_code == 401


def test_timeout_is_propagated_to_callers():
    timeout = requests.exceptions.Timeout("request timed out")
    conn = IoTDBRest().connect("root.sg", session=FakeSession(exception=timeout))

    with pytest.raises(requests.exceptions.Timeout, match="request timed out"):
        conn.execute_sql("SELECT 1")


def test_iotdb_compiler_maps_tree_time_measurements_and_types():
    db = IoTDBDatabase("root.sg")

    class Sensor(Model):
        temperature = FloatField()
        note = NCharField()
        ts = PrimaryKeyField()

        class Meta:
            database = db
            db_table = "sensor1"

    compiler = db.get_compiler()
    query = Sensor.select().where(Sensor.ts >= datetime.datetime(2023, 11, 14, 22, 13, 20))
    sql, params = query.sql(compiler)
    assert sql == (
        "SELECT temperature, note FROM root.sg.sensor1 "
        "WHERE (Time >= {})"
    )
    assert params == [datetime.datetime(2023, 11, 14, 22, 13, 20)]

    insert = InsertQuery(Sensor, [
        {"obj": Sensor._meta.primary_key, "value": Param("2023-11-14 22:13:20.000000")},
        {"obj": Sensor.temperature, "value": Param(21.5)},
        {"obj": Sensor.note, "value": Param("O'Reilly")},
    ])
    insert_sql, insert_params = insert.sql(compiler)
    assert insert_sql == (
        "INSERT INTO root.sg.sensor1(time, temperature, note) VALUES ({}, {}, {})"
    )
    assert insert_params == [datetime.datetime(2023, 11, 14, 22, 13, 20), 21.5, "O'Reilly"]
    assert compiler.create_timeseries("root.sg.sensor1.temperature", Sensor.temperature) == (
        "CREATE TIMESERIES root.sg.sensor1.temperature WITH DATATYPE=FLOAT, "
        "ENCODING=PLAIN, COMPRESSOR=SNAPPY"
    )
    assert compiler.create_timeseries("root.sg.sensor1.note", Sensor.note, safe=True).startswith(
        "CREATE TIMESERIES root.sg.sensor1.note "
    )


def test_adapter_rejects_tag_fields_in_tree_model():
    db = IoTDBDatabase("root.sg")
    with pytest.raises(NotImplementedError, match="database options"):
        db.alter_database(keep=30)


def test_mocked_crown_storage_group_schema_write_and_read_workflow():
    session = FakeSession([
        FakeResponse({"code": 200, "message": "Execute successfully"}),
        FakeResponse({"code": 200, "column_names": ["Database"], "data_types": ["TEXT"],
                      "timestamps": [], "values": [["root.sg"]]}),
        FakeResponse({"code": 200, "message": "Execute successfully"}),
        FakeResponse({"code": 200, "message": "Execute successfully"}),
        FakeResponse({"code": 200, "column_names": ["Device", "IsAligned"],
                      "data_types": ["TEXT", "BOOLEAN"], "timestamps": [],
                      "values": [["root.sg.sensor1"], [False]]}),
        FakeResponse({"code": 200, "message": "Execute successfully"}),
        FakeResponse({
            "code": 200,
            "column_names": ["ts", "root.sg.sensor1.temperature", "root.sg.sensor1.note"],
            "data_types": ["TIMESTAMP", "FLOAT", "TEXT"],
            "timestamps": [1700000000000],
            "values": [[21.5], ["ok"]],
        }),
    ])
    db = IoTDBDatabase("root.sg", session=session)

    class Sensor(Model):
        temperature = FloatField()
        note = NCharField()

        class Meta:
            database = db
            db_table = "sensor1"

    db.connect()
    assert "root.sg" in db.databases
    assert Sensor.create_table(safe=True)
    assert Sensor.table_exists()
    assert list(db.tables) == ["root.sg.sensor1"]
    assert "sg.sensor1" not in db.tables
    assert Sensor.insert(temperature=21.5, note="ok")
    row = Sensor.select().one()

    assert row.temperature == 21.5
    assert row.note == "ok"
    assert row.ts == datetime.datetime(2023, 11, 14, 22, 13, 20,
                                       tzinfo=datetime.timezone.utc)
    sql_calls = [call[1]["json"]["sql"] for call in session.calls]
    assert sql_calls[0] == "CREATE DATABASE root.sg"
    assert sql_calls[2].startswith("CREATE TIMESERIES root.sg.sensor1.temperature")
    assert sql_calls[5].startswith("INSERT INTO root.sg.sensor1(time, temperature, note)")


def test_existing_table_exists_fallback_remains_compatible():
    class LegacyDatabase(object):
        database = "legacy"

        def get_tables(self):
            return {"sensor": {"name": "sensor"}}

    class LegacySensor(Model):
        temperature = FloatField()

        class Meta:
            database = LegacyDatabase()
            db_table = "sensor"

    assert LegacySensor.table_exists()
