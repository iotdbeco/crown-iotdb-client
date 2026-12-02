Crown IoTDB 适配器
==================

Crown 通过 REST v2 和 Tree 模型为 Apache IoTDB 提供 Python ORM 风格的访问
接口。一个模型对应一个 device，普通字段对应 measurement，主键对应时间戳。

环境要求
--------

* Python 3 或更高版本
* 已启用 REST v2 的 IoTDB 服务

在当前工作副本中安装项目及依赖：

.. code-block:: console

    python -m pip install -e .

快速开始
--------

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

请求使用 HTTP Basic 认证。查询通过 ``POST /rest/v2/query`` 提交；写入和
DDL 通过 ``POST /rest/v2/nonQuery`` 提交。适配器会转义 SQL 参数。Python
``datetime`` 和主键时间字符串会按 UTC 转换为 Unix 时间戳。

配置与限制
----------

数据库参数填写 `root.sg` 一类的 Tree 路径。``timestamp_precision`` 必须与
服务端设置一致，可选 ``ms``、``us`` 或 ``ns``，默认值为 ``ms``。``row_limit`` 默认
为 ``-1``，表示不增加客户端行数限制。每条 REST 写入都会由服务端立即提交；
``commit`` 和 ``rollback`` 无法撤销已完成的写入。本适配器不支持 Table 模型，
也不支持跨多个 REST 请求的事务。

测试使用模拟 HTTP 响应，不验证与真实服务端的连接。
