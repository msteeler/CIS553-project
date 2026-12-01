"""Admin-only database views, reversible controls and a local account bootstrap."""
#imports needed for code
import argparse
from getpass import getpass
import os
from pathlib import Path
from uuid import uuid4

#external libraries
from dotenv import load_dotenv
from fastapi import HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import auth, store

#record admin actions in database
def audit(connection, actor, action, table, target, details):

    # Generate a unique ID for the administrative event.
    # Insert an audit event using the caller’s database transaction.
    event_id = str(uuid4())

    # Record the time of the administrative event.
    created_at = store.timestamp()

    # Construct the SQL insert statement.
    statement = store.admin_events.insert().values(
        id=event_id,
        actor=actor,
        created_at=created_at,
        action=action,
        target_table=table,
        target_id=target,
        details=details
    )

    # Execute the insert statement.
    connection.execute(statement)

#enable or disable user accounts
def set_access(db, actor, user_id, active, previous):
    # Validate that both account status values are Boolean.
    # Change account access only if the expected previous status still matches.
    if type(active) is not bool or type(previous) is not bool:
        raise ValueError('Supply the current and requested account status.')
    # Begin a database transaction.
    with db.begin() as connection:

        # Construct a query to locate the requested user.
        query = select(store.users).where(
        store.users.c.id == user_id
        )

        # Execute the database query.
        result = connection.execute(query)

        # Retrieve the first matching user record.
        row = result.mappings().first()
        # Verify that the requested user account exists.

        if row is None:
            raise HTTPException(404, 'Account not found.')
        # Protect administrator accounts and prevent self-modification.

        if row['role'] == 'admin' or user_id == actor:
            raise ValueError('Admin accounts cannot be disabled here.')
        # Prevent updates based on outdated account information.

        if row['is_active'] != previous:
            raise ValueError('The account changed. Refresh before saving.')
        # Skip the update if the account status is unchanged.

        if active == previous:
            return
        # Construct a query to update the requested account
        # only if its previous status has not changed.
        update_query = store.users.update().where(
            store.users.c.id == user_id,
            store.users.c.is_active == previous
        ).values(is_active=active)

        # Execute the account status update.
        changed = connection.execute(update_query)

        # Verify that exactly one account matched the update.
        if changed.rowcount != 1:
            raise ValueError(
            'The account changed. Refresh before saving.'
        )
        
        # Invalidate existing login sessions only when disabling an account.
        if not active:
            # Construct a query to delete the user's sessions.
            delete_query = store.sessions.delete().where(
                store.sessions.c.user_id == user_id
            )

            # Execute the session deletion.
            connection.execute(delete_query)
        # Determine the administrative action.
        if active:
            action = 'enable_user'
        else:
            action = 'disable_user'

        # Record the previous and new account status.
        details = {
            'username': row['username'],
            'before': previous,
            'after': active
        }

        # Record the administrative action in the audit table.
        audit(connection, actor, action, 'users', user_id, details)

#archive or restore RFQ's without deleting record
def set_archived(db, actor, rfq_id, archived, version):
    # Archive or restore an RFQ while retaining its record and history.
    if type(archived) is not bool or type(version) is not int:
        raise ValueError('Supply the current RFQ version and archive choice.')
        # Begin a database transaction.
    with db.begin() as connection:

        # Acquire a write lock without incrementing the RFQ version.
        lock_query = store.rfqs.update().where(
            store.rfqs.c.id == rfq_id,
            store.rfqs.c.version == version
        ).values(version=version)

        # Execute the conditional update.
        locked = connection.execute(lock_query)

        # Reject the operation if the expected RFQ version does not match.
        if locked.rowcount != 1:
            raise ValueError(
            'The RFQ changed. Refresh before saving.'
        )
        # Construct a query to retrieve the requested RFQ data.
        query = select(store.rfqs.c.data).where(
        store.rfqs.c.id == rfq_id
        )

        # Execute the database query.
        result = connection.execute(query)

        # Retrieve the RFQ data from exactly one matching record.
        data = result.scalar_one()
        # Retrieve the RFQ processing information.
        processing = data.get('processing', {})

        # Retrieve the current processing status.
        processing_status = processing.get('status')

        # Prevent archive status changes while the RFQ is processing.
        if processing_status == 'running':
            raise ValueError(
            'Wait for RFQ processing to finish before archiving.'
            )
        # Retrieve the current archive status, defaulting to False if missing.
        previous = bool(data.get('archived'))
        # Skip the update if the requested archive status is unchanged.
        if archived == previous:
            return
        # Update the in-memory record before saving it to the database.
        updated_at = store.timestamp()
        data['archived'] = archived
        data['updated_at'] = updated_at

        if archived:
            action = 'archive_rfq'
        else:
            action = 'restore_rfq'

        # Preserve existing history and add the new administrative event.
        history = list(data.get('history', []))
        history.append({
            'operation': action,
            'at': updated_at,
            'actor_user_id': actor
        })
        data['history'] = history
        # Restoring makes the records visible; it never reopens bidding automatically.
        if archived:
            connection.execute(store.publications.update().where(store.publications.c.rfq_id == rfq_id,
                store.publications.c.status == 'open').values(status='closed'))
        connection.execute(store.rfqs.update().where(store.rfqs.c.id == rfq_id).values(data=data, version=version + 1))
        audit(connection, actor, action, 'rfqs', rfq_id, {'before': previous, 'after': archived, 'title': data.get('title')})

#exclude sensitive database columns
def visible_columns(table):
    # Exclude password hashes, session token hashes and CSRF values from table views.
    hidden_columns = {'password_hash', 'token_hash', 'csrf'}
    columns = []
    for column in table.c:
        if column.name not in hidden_columns:
            columns.append(column)
    return columns

#create admin api endpoints
def register_routes(app, db, json_body):
    @app.get('/api/admin/tables')
    #retrieve database tables names and record count
    # Register endpoints restricted to administrator accounts.
    def tables(request: Request):
        # Validate the account status form and invoke the account access operation.
        auth.require_role(request, 'admin')
        with db.connect() as connection:
            counts = [{'name': table.name, 'count': connection.scalar(select(func.count()).select_from(table))}
                      for table in store.metadata.sorted_tables]
        return {'database': db.dialect.name, 'tables': counts}

    @app.get('/api/admin/tables/{table_name}')
    #retrieve records from database table
    def rows(table_name: str, request: Request, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
        # Validate the archive form and invoke the archive operation.
        auth.require_role(request, 'admin')
        table = store.metadata.tables.get(table_name)
        if table is None:
            raise HTTPException(404, 'Unknown database table.')
        columns = visible_columns(table)
        user_column = {'rfqs': 'owner', 'sessions': 'user_id'}.get(table_name)
        if user_column:
            columns = [store.users.c.username.label(column.name) if column.name == user_column else column for column in columns]
            query = select(*columns).select_from(table.outerjoin(store.users, table.c[user_column] == store.users.c.id))
        else:
            query = select(*columns)
        with db.connect() as connection:
            total = connection.scalar(select(func.count()).select_from(table))
            items = connection.execute(query.order_by(*table.primary_key.columns).offset(offset).limit(limit)).mappings().all()
        return {'table': table_name, 'columns': [column.name for column in columns],
                'rows': [dict(item) for item in items], 'offset': offset, 'total': total}

    @app.post('/api/admin/users/{user_id}/access')
    #account access modifications
    async def access(user_id: str, request: Request):
        # Create an administrator locally and record the creation in the audit log.
        user = auth.require_role(request, 'admin')
        body = await json_body(request)
        if set(body) != {'active', 'previous_active'}:
            raise ValueError('Supply the account status form.')
        set_access(db, user['id'], user_id, body['active'], body['previous_active'])
        return {'ok': True}

    @app.post('/api/admin/rfqs/{rfq_id}/archive')
    #RFQ archive requests
    async def archive(rfq_id: str, request: Request):
        # Read command-line arguments and securely prompt for the administrator password.
        user = auth.require_role(request, 'admin')
        body = await json_body(request)
        if set(body) != {'archived', 'version'}:
            raise ValueError('Supply the RFQ archive form.')
        set_archived(db, user['id'], rfq_id, body['archived'], body['version'])
        return {'ok': True}

#create admin account
def create_admin(db, username, password, *, via='local_cli'):
    username, password = auth.credentials({'username': username, 'password': password})
    store.initialize_database(db)
    identifier = str(uuid4())
    with db.begin() as connection:
        connection.execute(store.users.insert().values(id=identifier, username=username, role='admin',
            display_name=username, password_hash=auth.password_hash(password), is_active=True))
        audit(connection, identifier, 'create_admin', 'users', identifier, {'username': username, 'via': via})


def bootstrap_admin(db):
    """Create a configured admin once, without promoting or resetting existing users."""
    username = os.environ.get('RFQ_ADMIN_USERNAME')
    password = os.environ.get('RFQ_ADMIN_PASSWORD')
    if not username and not password:
        return
    if not username or not password:
        raise ValueError('Set both RFQ_ADMIN_USERNAME and RFQ_ADMIN_PASSWORD.')
    username, password = auth.credentials({'username': username, 'password': password})
    with db.connect() as connection:
        role = connection.scalar(select(store.users.c.role).where(store.users.c.username == username))
    if role is not None:
        if role != 'admin':
            raise ValueError('RFQ_ADMIN_USERNAME already belongs to a non-admin account. Choose another username.')
        return
    create_admin(db, username, password, via='environment')

#command line for creating admin
def main():
    # Return a paginated table view, replacing selected user IDs with usernames.
    parser = argparse.ArgumentParser(description='Create an admin locally; public signup cannot create admins.')
    parser.add_argument('--username', required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    load_dotenv(root / '.env', override=False, interpolate=False)
    password = getpass('Admin password (12–128 characters): ')
    if password != getpass('Confirm password: '):
        parser.exit(1, 'Passwords do not match.\n')
    directory = Path(os.environ.get('RFQ_APP_DATA', root / 'data/app')).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    db = store.open_database(os.environ.get('DATABASE_URL', 'sqlite:///' + str(directory / 'rfq.sqlite3')))
    try:
        create_admin(db, args.username, password)
    except (ValueError, IntegrityError) as error:
        parser.exit(1, ('That username already exists.' if isinstance(error, IntegrityError) else str(error)) + '\n')
    finally:
        db.dispose()
    print('Admin created. Sign in through the normal login page.')


if __name__ == '__main__':
    main()
