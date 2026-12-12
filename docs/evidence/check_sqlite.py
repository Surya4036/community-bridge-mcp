"""Empirical check for review point 6: does an explicit BEGIN IMMEDIATE take the write lock
under the default (legacy) isolation_level, and what does the implicit transaction do?"""
import os
import sqlite3
import tempfile

path = os.path.join(tempfile.mkdtemp(), "t.db")
setup = sqlite3.connect(path)
setup.execute("create table t(x)")
setup.commit()
setup.close()


def other_can_write():
    o = sqlite3.connect(path, timeout=0)
    try:
        o.execute("begin immediate")
        o.execute("rollback")
        return True
    except sqlite3.OperationalError as e:
        return f"blocked ({e})"
    finally:
        o.close()


# Case A: default isolation_level, explicit BEGIN IMMEDIATE.
a = sqlite3.connect(path)
print("A default isolation_level =", repr(a.isolation_level))
a.execute("begin immediate")
print("A in_transaction after explicit BEGIN IMMEDIATE:", a.in_transaction)
print("A other writer during it:", other_can_write())
a.execute("select * from t").fetchall()
a.execute("insert into t values (1)")
print("A still in same txn after insert:", a.in_transaction)
a.commit()
a.close()

# Case B: default isolation_level, no explicit BEGIN: SELECT then INSERT.
b = sqlite3.connect(path)
b.execute("select * from t").fetchall()
print("B in_transaction after SELECT only:", b.in_transaction)
b.execute("insert into t values (2)")
print("B in_transaction after INSERT (implicit deferred BEGIN):", b.in_transaction)
b.rollback()
b.close()

# Case C: autocommit=True (3.12+), explicit BEGIN IMMEDIATE.
c = sqlite3.connect(path, autocommit=True)
c.execute("begin immediate")
print("C other writer during it:", other_can_write())
c.execute("rollback")
c.close()
