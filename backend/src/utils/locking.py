def row_lock(statement, session):
    """生产库（MySQL/PostgreSQL）加行锁串行化；SQLite 不支持该语法，跳过。"""
    if session.bind is not None and session.bind.dialect.name == "sqlite":
        return statement
    return statement.with_for_update()


def row_lock_skip_locked(statement, session):
    if session.bind is not None and session.bind.dialect.name == "sqlite":
        return statement
    return statement.with_for_update(skip_locked=True)
