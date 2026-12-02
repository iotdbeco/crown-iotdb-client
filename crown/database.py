import threading
from .common import *
from .query import *
from .field import PrimaryKeyField
from .eng_iotdbrest import IoTDBError


class Database(object):
    commit_select = False
    compiler_class = QueryCompiler
    empty_limit = False
    field_overrides = {}
    for_update = False
    interpolation = '{}'
    op_overrides = {}
    quote_char = '"'
    reserved_tables = []
    sequences = False
    subquery_delete_same_table = True

    def __init__(self, database,canDict=False, threadlocals=False, autocommit=True,
                 fields=None, ops=None, **connect_kwargs):
        self.init(database, **connect_kwargs)

        if threadlocals:
            self.__local = threading.local()
        else:
            self.__local = type('DummyLocal', (object,), {})

        self._conn_lock = threading.Lock()
        self.autocommit = autocommit
        self.databases = {}
        self.tables = {}
        self.stables = {}
        self.field_overrides = dict_update(self.field_overrides, fields or {})
        self.op_overrides = dict_update(self.op_overrides, ops or {})
        self.curSql =''
        self.canDict = canDict

    def init(self, database, **connect_kwargs):
        self.deferred = database is None
        self.database = database
        self.connect_kwargs = connect_kwargs

    def connect(self):
        with self._conn_lock:
            if self.deferred:
                raise Exception('Error, database not properly initialized before opening connection')
            self.__local.conn = self._connect(self.database, **self.connect_kwargs)
            self.__local.closed = False
            self.create_database(safe=True)
            # self.get_databases()

    def close(self):
        with self._conn_lock:
            if self.deferred:
                raise Exception('Error, database not properly initialized before closing connection')
            self._close(self.__local.conn)
            self.__local.closed = True

    def get_conn(self):
        if not hasattr(self.__local, 'closed') or self.__local.closed:
            self.connect()
        return self.__local.conn

    def is_closed(self):
        return getattr(self.__local, 'closed', True)

    def get_cursor(self):
        return self.get_conn().cursor()

    def _close(self, conn):
        conn.close()

    def _connect(self, database, **kwargs):
        raise NotImplementedError

    @classmethod
    def register_fields(cls, fields):
        cls.field_overrides = dict_update(cls.field_overrides, fields)

    @classmethod
    def register_ops(cls, ops):
        cls.op_overrides = dict_update(cls.op_overrides, ops)

    def rows_affected(self, cursor):
        return cursor.rowcount

    def get_compiler(self):
        return self.compiler_class(
            self.quote_char, self.interpolation, self.field_overrides,
            self.op_overrides)

    def execute(self, query):
        sql, params = query.sql(self.get_compiler())
        if isinstance(query, SelectQuery):
            commit = self.commit_select
        else:
            commit = query.require_commit
        return self.execute_sql(sql, params, commit)

    def execute_sql(self, sql, params=None, require_commit=True):
        cursor = self.get_cursor()
        # logger.debug((sql, params))
        res = cursor.execute(sql, params or (),self.canDict)
        self.curSql =cursor.sqlStr
        if res:
            if require_commit:
                self.commit()
            # logger.debug(cursor.head,str(cursor.rows))
            return cursor
        return None

    def commit(self):
        self.get_conn().commit()

    def rollback(self):
        self.get_conn().rollback()
    
    def get_supertables(self):
        qc = self.get_compiler()
        res= self.execute_sql(qc.show_tables(self.database,super=True))
        self.stables={}
        for item in res.data:
            if item:
                self.stables[item[0]] = dict(zip(res.head, item))
        return self.stables

    def get_tables(self):
        qc = self.get_compiler()
        res= self.execute_sql(qc.show_tables(self.database,super=False))
        self.tables={}
        for item in res.data:
            if item:
                self.tables[item[0]] = dict(zip(res.head, item))
        return self.tables

    # def get_indexes_for_table(self, table):
    #     raise NotImplementedError

    def create_database(self,safe=False,keep= None,comp=None,replica=None,quorum=None,blocks=None):
        qc = self.get_compiler()
        res = self.execute_sql(qc.create_database(self.database,safe=safe,keep= keep,comp=comp,replica=replica,quorum=quorum,blocks=blocks))
        self.get_databases()
        return [[0]] == res
    
    def get_databases(self):
        qc = self.get_compiler()
        res= self.execute_sql(qc.show_database(self.database))
        self.databases={}
        for item in res.data:
            if item:
                self.databases[item[0]] = dict(zip(res.head, item))
        return self.databases
    
    def drop_database(self,safe=True):
        qc = self.get_compiler()
        res = self.execute_sql(qc.drop_database(self.database,safe=safe))
        self.get_databases()
        return [[0]] == res
    
    def alter_database(self,keep= None,comp=None,replica=None,quorum=None,blocks=None):
        qc = self.get_compiler()
        res = self.execute_sql(qc.alter_database(self.database,keep= keep,comp=comp,replica=replica,quorum=quorum,blocks=blocks))
        self.get_databases()
        return [[0]] == res

    def create_table(self, model_class,safe=False):
        qc = self.get_compiler()
        return [[0]] == self.execute_sql(qc.create_table(model_class,safe=safe))

    def drop_table(self, model_class, safe=False):
        qc = self.get_compiler()
        return [[0]] == self.execute_sql(qc.drop_table(model_class, safe))
    
    def describe_table(self, model_class):
        qc = self.get_compiler()
        return self.execute_sql(qc.describe_table(model_class))
    def describe_table_name(self, table_name):
        return self.execute_sql('DESCRIBE %s.%s' % (self.database,table_name),[])
    def change_table_tagvalue(self, model_class,name,value):
        qc = self.get_compiler()
        return self.execute_sql(qc.change_table_tagvalue(model_class,name,value))
    def add_tag(self, model_class,value):
        qc = self.get_compiler()
        return self.execute_sql(qc.add_tag(model_class,value))
    def drop_tag(self, model_class,name):
        qc = self.get_compiler()
        return self.execute_sql(qc.drop_tag(model_class,name))
    def change_tag_name(self, model_class,name,newname):
        qc = self.get_compiler()
        return self.execute_sql(qc.change_tag_name(model_class,name,newname))
    def raw_sql(self, sql, *params):
        return self.execute_sql(sql.replace("?", "{}"),params)
class TdEngineDatabase(Database):
    def _connect(self, database, version=3,**kwargs):
        if version ==2:
            from .eng_taosrestful import taos_resetful
            return taos_resetful.connect(database=database, **kwargs)
        elif version ==3:
            from .eng_taosrestful3 import taos_resetful
            return taos_resetful.connect(database=database, **kwargs)


class IoTDBQueryCompiler(QueryCompiler):
    """Compile Crown models to Apache IoTDB's Tree SQL dialect."""

    field_map = {
        'int': 'INT32',
        'smallint': 'INT32',
        'tinyint': 'INT32',
        'bigint': 'INT64',
        'float': 'FLOAT',
        'double': 'DOUBLE',
        'nchar': 'TEXT',
        'binary': 'TEXT',
        'varchar': 'TEXT',
        'datetime': 'TIMESTAMP',
        'bool': 'BOOLEAN',
        'primary_key': 'TIMESTAMP',
    }

    def parse_expr(self, expr, alias_map=None):
        if isinstance(expr, PrimaryKeyField):
            sql = 'Time'
            if expr._alias:
                sql += ' AS {}'.format(expr._alias)
            if expr.negated:
                sql = 'NOT {}'.format(sql)
            return sql, []
        return super(IoTDBQueryCompiler, self).parse_expr(expr, alias_map)

    def parse_select_query(self, query, start=1, alias_map=None):
        model = query.model_class
        if query._interval is not None:
            raise NotImplementedError('Crown interval/fill syntax is not supported by this adapter')
        if query._group_by:
            raise NotImplementedError('Crown field grouping is not supported by IoTDB Tree SQL')
        if query._offset and query._limit is None:
            raise NotImplementedError('IoTDB OFFSET requires an explicit LIMIT')
        for clause in query._order_by or ():
            ordered = getattr(clause, 'param', clause)
            if not isinstance(ordered, PrimaryKeyField):
                raise NotImplementedError('IoTDB Tree ordering is supported on Time only')
        parts = ['SELECT']
        if query._distinct:
            parts.append(query._distinct)

        selections = []
        params = []
        for expr in query._select:
            if isinstance(expr, PrimaryKeyField):
                # IoTDB returns the timestamp vector with every raw series.
                continue
            else:
                parsed, expr_params = self.parse_expr(expr, alias_map)
                selections.append(parsed)
                params.extend(expr_params)
        parts.append(', '.join(selections) if selections else '*')
        parts.append('FROM %s' % self.quote(model._meta.db_table))

        where, where_params = self.parse_query_node(query._where, alias_map)
        if where:
            parts.append('WHERE %s' % where)
            params.extend(where_params)
        if query._group_by:
            group_by, group_params = self.parse_expr_list(query._group_by, alias_map)
            parts.append('GROUP BY %s' % group_by)
            params.extend(group_params)
        if query._order_by:
            order_by, _ = self.parse_expr_list(query._order_by, alias_map)
            parts.append('ORDER BY %s' % order_by)
        if query._limit:
            parts.append('LIMIT %s' % query._limit)
        if query._offset:
            parts.append('OFFSET %s' % query._offset)
        return ' '.join(parts), params

    def parse_insert_query(self, query):
        model = query.model_class
        sets, params, columns = [], [], []
        for item in query._insert:
            field = item.get('obj')
            value = item.get('value')
            column, _ = self.parse_expr(field)
            value_sql, raw_params = self.parse_expr(value)
            value_params = [None if param is None else field.db_value(param)
                            for param in raw_params]
            if isinstance(field, PrimaryKeyField):
                from .eng_iotdbrest import _parse_datetime
                converted = []
                for param in value_params:
                    if param is None:
                        raise ValueError('IoTDB time values cannot be NULL')
                    if isinstance(param, str) and param.isdigit():
                        param = int(param)
                    else:
                        parsed_datetime = _parse_datetime(param)
                        if parsed_datetime is not None:
                            param = parsed_datetime
                        elif isinstance(param, str):
                            raise ValueError('IoTDB time strings must be valid datetimes or epoch values')
                    converted.append(param)
                value_params = converted
                column = 'time'
            columns.append(column)
            sets.append((column, value_sql))
            params.extend(value_params)
        return ('INSERT INTO {}({}) VALUES ({})'.format(
            self.quote(model._meta.db_table), ', '.join(columns),
            ', '.join(value for _, value in sets)), params)

    def create_timeseries(self, path, field, safe=False):
        prefix = 'CREATE TIMESERIES'
        datatype = self.get_field(field.get_db_field())
        return ('{} {} WITH DATATYPE={}, ENCODING=PLAIN, COMPRESSOR=SNAPPY'
                .format(prefix, path, datatype))

    def create_database(self, database, safe=False, **kwargs):
        prefix = 'CREATE DATABASE'
        return '{} {}'.format(prefix, database)

    def drop_database(self, database, safe=False):
        prefix = 'DROP DATABASE'
        return '{} {}'.format(prefix, database)

    def parse_createsontable_query(self, query, safe=True):
        raise NotImplementedError('IoTDB Tree does not support this table operation')

    def parse_create_table(self, model_class, safe=False):
        raise NotImplementedError('Use IoTDBDatabase.create_table to create Tree measurements')


class IoTDBDatabase(Database):
    """Apache IoTDB REST v2 database using the Tree data model.

    Crown's ``database`` is an IoTDB storage-group path (for example
    ``root.sg``); each Crown model maps to a device below that path.
    """

    compiler_class = IoTDBQueryCompiler

    def _connect(self, database, **kwargs):
        from .eng_iotdbrest import iotdb_rest
        return iotdb_rest.connect(database=database, **kwargs)

    def execute(self, query):
        sql, params = query.sql(self.get_compiler())
        commit = self.commit_select if isinstance(query, SelectQuery) else query.require_commit
        return self.execute_sql(
            sql, params, commit,
            time_column=query.model_class._meta.primary_key.db_column,
            device_path=query.model_class._meta.db_table,
        )

    def execute_sql(self, sql, params=None, require_commit=True,
                    time_column=None, device_path=None):
        cursor = self.get_cursor()
        res = cursor.execute(sql, params or (), self.canDict,
                             time_column=time_column, device_path=device_path)
        self.curSql = cursor.sqlStr
        if res and require_commit:
            self.commit()
        return cursor if res else None

    def create_database(self, safe=False, keep=None, comp=None, replica=None,
                        quorum=None, blocks=None):
        if any(value is not None for value in (keep, comp, replica, quorum, blocks)):
            raise NotImplementedError('IoTDB storage groups do not accept database options')
        try:
            self.execute_sql(self.get_compiler().create_database(self.database))
        except IoTDBError as exc:
            if not safe or exc.code != 501:
                raise
        self.get_databases()
        return True

    def drop_database(self, safe=True):
        if safe and self.database not in self.get_databases():
            return True
        res = self.execute_sql(self.get_compiler().drop_database(self.database))
        self.get_databases()
        return [[0]] == res

    def alter_database(self, **kwargs):
        raise NotImplementedError('IoTDB does not support database options')

    def get_databases(self):
        res = self.execute_sql('SHOW DATABASES', require_commit=False)
        databases = {}
        for row in res.data:
            if row:
                name = row[0]
                databases[name] = dict(zip(res.head, row))
        self.databases = databases
        return self.databases

    def get_tables(self):
        res = self.execute_sql('SHOW DEVICES {}.**'.format(self.database), require_commit=False)
        tables = {}
        for row in res.data:
            if not row:
                continue
            device = str(row[0]).strip()
            tables[device] = dict(zip(res.head, row))
        self.tables = tables
        return self.tables

    def table_exists(self, model_class):
        path = model_class._meta.db_table
        tables = self.get_tables()
        return path in tables or path.lower() in {name.lower() for name in tables}

    def get_supertables(self):
        raise NotImplementedError('IoTDB Tree does not support this model operation')

    def create_table(self, model_class, safe=False):
        if model_class._tags:
            raise NotImplementedError('IoTDB Tree models do not support tag fields')
        fields = [field for field in model_class._meta.get_fields()
                  if not isinstance(field, PrimaryKeyField)]
        if not fields:
            raise ValueError('IoTDB devices require at least one measurement field')
        compiler = self.get_compiler()
        for field in fields:
            sql = compiler.create_timeseries(
                '{}.{}'.format(model_class._meta.db_table, field.db_column), field, safe=safe)
            try:
                self.execute_sql(sql)
            except IoTDBError as exc:
                if not safe or exc.code != 506:
                    raise
        return True

    def drop_table(self, model_class, safe=False):
        if model_class._tags:
            raise NotImplementedError('IoTDB Tree models do not support tag fields')
        path = model_class._meta.db_table
        if safe and path not in self.get_tables():
            return True
        self.execute_sql('DELETE TIMESERIES {}.*'.format(path))
        return True

    def describe_table(self, model_class):
        return self._describe_device(model_class._meta.db_table,
                                     model_class._meta.primary_key.db_column)

    def describe_table_name(self, table_name):
        path = table_name if str(table_name).startswith(self.database + '.') else '{}.{}'.format(
            self.database, table_name)
        return self._describe_device(path, 'ts')

    def _describe_device(self, path, time_column):
        res = self.execute_sql('SHOW TIMESERIES {}.*'.format(path), require_commit=False)
        rows = [[time_column, 'TIMESTAMP', None, 'FIELD']]
        head = [str(name).lower() for name in res.head]
        path_idx = next((i for i, name in enumerate(head) if name in ('timeseries', 'timeseries_name')), 0)
        type_idx = next((i for i, name in enumerate(head) if name in ('datatype', 'data_type')), None)
        for row in res.data:
            if not row:
                continue
            series = str(row[path_idx])
            name = series.rsplit('.', 1)[-1]
            datatype = str(row[type_idx]) if type_idx is not None and type_idx < len(row) else 'TEXT'
            legacy_type = {
                'INT32': 'INT', 'INT64': 'BIGINT', 'BOOLEAN': 'BOOL',
                'TEXT': 'NCHAR', 'STRING': 'NCHAR', 'DATE': 'NCHAR',
            }.get(datatype.upper(), datatype.upper())
            length = 255 if legacy_type == 'NCHAR' else None
            rows.append([name, legacy_type, length, 'FIELD'])
        from .eng_iotdbrest import Cursor
        cursor = Cursor(self.get_conn())
        cursor.head = ['Field', 'Type', 'Length', 'Note']
        cursor.data = rows
        cursor.rowcount = len(rows)
        cursor.extend(rows)
        return cursor

    def change_table_tagvalue(self, model_class, name, value):
        raise NotImplementedError('IoTDB Tree does not support tag fields')

    def add_tag(self, model_class, value):
        raise NotImplementedError('IoTDB Tree does not support tag fields')

    def drop_tag(self, model_class, name):
        raise NotImplementedError('IoTDB Tree does not support tag fields')

    def change_tag_name(self, model_class, name, newname):
        raise NotImplementedError('IoTDB Tree does not support tag fields')


default_database = TdEngineDatabase('demo',host='localhost')