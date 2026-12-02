"""Apache IoTDB REST v2 transport for Crown's Tree model."""

from datetime import date, datetime, time, timezone

import requests

from .common import logger

_PRECISION_UNITS = {"ms": 1000, "us": 1000000, "ns": 1000000000}


class IoTDBError(Exception):
    """An HTTP, protocol, or server-side IoTDB error."""

    def __init__(self, message, code=None, status_code=None):
        super(IoTDBError, self).__init__(message)
        self.code = code
        self.status_code = status_code


def _parse_datetime(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time.min)
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                pass
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _epoch_value(value, precision="ms"):
    value = _parse_datetime(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        delta = value.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
        microseconds = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
        if precision == "ms":
            return microseconds // 1000
        if precision == "us":
            return microseconds
        return microseconds * 1000
    return None


def _sql_literal(value, precision="ms"):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime, date)):
        timestamp = _epoch_value(value, precision)
        return str(timestamp) if timestamp is not None else "NULL"
    if isinstance(value, str):
        return "'{}'".format(value.replace("\\", "\\\\").replace("'", "\\'"))
    if isinstance(value, (int, float)):
        return str(value)
    raise TypeError("Unsupported IoTDB SQL parameter type: {}".format(type(value).__name__))


def _interpolate(sql, params, precision="ms"):
    params = tuple(params or ())
    if not params:
        return sql
    pieces = sql.split("{}")
    if len(pieces) - 1 != len(params):
        raise ValueError("SQL placeholder count does not match parameter count")
    result = [pieces[0]]
    for value, suffix in zip(params, pieces[1:]):
        result.extend((_sql_literal(value, precision), suffix))
    return "".join(result)


def _as_datetime(value, precision="ms"):
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / _PRECISION_UNITS[precision], tz=timezone.utc)
    if isinstance(value, str):
        try:
            return datetime.fromtimestamp(
                float(value) / _PRECISION_UNITS[precision], tz=timezone.utc)
        except ValueError:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return value
    return value


class Row(list):
    def __init__(self, values, head):
        super(Row, self).__init__(values)
        self.head = head

    def __getitem__(self, key):
        if not isinstance(key, int):
            try:
                key = self.head.index(key)
            except ValueError:
                return None
        return super(Row, self).__getitem__(key)

    def get(self, key):
        try:
            return self[key]
        except (IndexError, TypeError):
            return None


class Cursor(list):
    def __init__(self, conn):
        super(Cursor, self).__init__()
        self.conn = conn
        self.status = ""
        self.rowcount = 0
        self.head = []
        self.data = []
        self.data_types = []
        self.err_code = None
        self.err_desc = ""
        self.sqlStr = ""

    def execute(self, sql, param=(), canDict=False, time_column=None, device_path=None):
        self.sqlStr = _interpolate(sql, param, self.conn.timestamp_precision)
        logger.debug(("execute IoTDB SQL ->", self.sqlStr))
        response = self.conn.execute_sql(self.sqlStr)
        if not isinstance(response, dict):
            raise IoTDBError("IoTDB returned a non-JSON response")

        code = response.get("code")
        query_result = isinstance(response.get('values'), list) and any(
            key in response for key in ('column_names', 'expressions'))
        if code not in (200, 0) and not (code is None and query_result):
            self.err_code = code
            self.err_desc = response.get("message") or response.get("error") or str(response)
            raise IoTDBError(self.err_desc, code=code)

        self.status = "succ"
        if query_result:
            self.head, self.data_types, self.data = self._query_rows(
                response, time_column=time_column, device_path=device_path,
                precision=self.conn.timestamp_precision)
            self.rowcount = len(self.data)
        else:
            # Keep Crown's existing DDL/DML convention: successful writes are [[0]].
            self.head = ["code"]
            self.data_types = ["INT32"]
            self.data = [[0]]
            self.rowcount = int(response.get("rows", 0) or 0)

        if canDict:
            rows = [Row(row, self.head) for row in self.data]
        else:
            rows = self.data
        self.data = rows
        super(Cursor, self).__init__(rows)
        return True

    @staticmethod
    def _query_rows(response, time_column=None, device_path=None, precision="ms"):
        columns = list(response.get("column_names") or response.get("expressions") or [])
        data_types = list(response.get("data_types") or [])
        timestamps = list(response.get("timestamps") or [])
        values = list(response.get("values") or [])

        time_names = {"time"}
        if time_column:
            time_names.add(str(time_column).lower())
        time_index = next((i for i, name in enumerate(columns)
                           if str(name).lower() in time_names), None)
        has_time_column = time_index is not None

        # REST v2 returns timestamps separately and values as column-oriented arrays.
        value_columns = values
        if time_index is not None and len(values) == len(columns):
            value_columns = values[:time_index] + values[time_index + 1:]
        value_names = [name for i, name in enumerate(columns) if not has_time_column or i != time_index]
        value_types = [kind for i, kind in enumerate(data_types) if not has_time_column or i != time_index]

        if not timestamps and has_time_column and len(values) == len(columns):
            timestamps = values[time_index]
        row_count = len(timestamps) if timestamps else max(
            (len(column) for column in value_columns), default=0)

        head = []
        if has_time_column or timestamps:
            head.append(time_column or "Time")
        for name in value_names:
            name = str(name)
            if device_path and name.startswith(device_path + "."):
                name = name[len(device_path) + 1:]
            head.append(name)

        rows = []
        for row_index in range(row_count):
            row = []
            if has_time_column or timestamps:
                timestamp = timestamps[row_index] if row_index < len(timestamps) else None
                row.append(_as_datetime(timestamp, precision))
            for column_index, column in enumerate(value_columns):
                value = column[row_index] if row_index < len(column) else None
                kind = str(value_types[column_index]).upper() if column_index < len(value_types) else ""
                if kind in ("TIMESTAMP", "DATE"):
                    value = _as_datetime(value, precision) if kind == "TIMESTAMP" else value
                elif kind != "TEXT" and isinstance(value, str) and value.lower() == "null":
                    value = None
                elif kind in ("INT32", "INT64") and value is not None:
                    value = int(value)
                elif kind in ("FLOAT", "DOUBLE") and value is not None:
                    value = float(value)
                elif kind == "BOOLEAN" and isinstance(value, str):
                    value = value.lower() == "true"
                row.append(value)
            rows.append(row)
        return head, data_types, rows


class Connection(object):
    def __init__(self, base_url, user, passwd, timeout, verify, timestamp_precision,
                 row_limit, session=None):
        self.base_url = base_url.rstrip("/")
        self.user = user
        self.passwd = passwd
        self.timeout = timeout
        self.verify = verify
        self.timestamp_precision = timestamp_precision
        self.row_limit = row_limit
        self.session = session or requests.Session()

    def execute_sql(self, sql):
        query_prefixes = ("SELECT", "SHOW", "LIST", "COUNT", "DESCRIBE", "EXPLAIN")
        path = "query" if sql.lstrip().upper().startswith(query_prefixes) else "nonQuery"
        url = "{}/{}".format(self.base_url, path)
        body = {"sql": sql}
        if path == "query" and self.row_limit > 0:
            body["row_limit"] = self.row_limit
        response = self.session.post(
            url,
            json=body,
            auth=(self.user, self.passwd),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=self.timeout,
            verify=self.verify,
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise IoTDBError("IoTDB returned invalid JSON (HTTP {})".format(response.status_code),
                             status_code=response.status_code) from exc
        if not isinstance(payload, dict):
            raise IoTDBError("IoTDB returned a non-object JSON response",
                             status_code=response.status_code)
        if not response.ok:
            message = payload.get("message") or payload.get("error") or response.reason
            raise IoTDBError(message, code=payload.get("code"), status_code=response.status_code)
        return payload

    def cursor(self):
        return Cursor(self)

    def close(self):
        self.session.close()

    def commit(self):
        # IoTDB REST statements are committed by the server as they execute.
        return None

    def rollback(self):
        return None


class IoTDBRest(object):
    def connect(self, database, host="localhost", port=18080, user="root", passwd="root",
                timeout=10, verify=True, https=False, timestamp_precision="ms",
                row_limit=10000, session=None, **kwargs):
        if kwargs:
            unknown = ", ".join(sorted(kwargs))
            raise TypeError("Unexpected IoTDB connection option(s): {}".format(unknown))
        timestamp_precision = str(timestamp_precision).lower()
        if timestamp_precision not in _PRECISION_UNITS:
            raise ValueError("timestamp_precision must be one of ms, us, or ns")
        if not isinstance(row_limit, int) or row_limit < -1:
            raise ValueError("row_limit must be -1 or a non-negative integer")
        scheme = "https" if https else "http"
        base_url = "{}://{}:{}/rest/v2".format(scheme, host, port)
        return Connection(base_url, user, passwd, timeout, verify, timestamp_precision,
                          row_limit, session=session)


iotdb_rest = IoTDBRest()
