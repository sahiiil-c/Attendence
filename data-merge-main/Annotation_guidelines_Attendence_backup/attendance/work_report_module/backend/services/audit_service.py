import json

from ..context import now_str


def log(conn, actor, action, entity, entity_id=None, intern_id=None, work_date=None, details=None):
    """Append one audit record (caller commits).  The table rejects UPDATE and DELETE."""
    conn.execute("INSERT INTO wr_audit(at,actor,action,entity,entity_id,intern_id,work_date,details) VALUES(?,?,?,?,?,?,?,?)",
                 (now_str(), actor, action, entity, entity_id, intern_id, work_date,
                  json.dumps(details, ensure_ascii=False) if details is not None else None))


def list_audit(conn, limit=100, offset=0, intern_id=None, action=None):
    where, args = [], []
    if intern_id: where.append("a.intern_id=?"); args.append(intern_id)
    if action: where.append("a.action=?"); args.append(action)
    sql = ("SELECT a.*, i.name AS intern_name, i.code AS intern_code FROM wr_audit a LEFT JOIN interns i ON i.id=a.intern_id"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY a.id DESC LIMIT ? OFFSET ?")
    out = []
    for r in conn.execute(sql, args + [limit, offset]):
        d = dict(r)
        try: d["details"] = json.loads(d["details"]) if d["details"] else None
        except ValueError: pass
        out.append(d)
    return out
