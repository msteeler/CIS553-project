from datetime import datetime, timezone

# Using sqlalchemy library to query database using Python
from sqlalchemy import Boolean, Column, ForeignKey, Integer, JSON, MetaData, String, Table, UniqueConstraint, create_engine, inspect, select, text, true

metadata = MetaData()
users = Table("users", metadata,
    Column("id", String(36), primary_key=True), Column("username", String(80), unique=True, nullable=False),
    Column("password_hash", String(256), nullable=False), Column("role", String(16), nullable=False),
    Column("display_name", String(80)), Column("is_active", Boolean, nullable=False, server_default=true()))
sessions = Table("sessions", metadata,
    Column("token_hash", String(64), primary_key=True), Column("user_id", ForeignKey("users.id"), nullable=False),
    Column("csrf", String(64), nullable=False), Column("expires", Integer, nullable=False))
rfqs = Table("rfqs", metadata,
    Column("id", String(36), primary_key=True), Column("owner", ForeignKey("users.id"), nullable=False, index=True),
    Column("title", String(160), nullable=False), Column("version", Integer, nullable=False), Column("data", JSON, nullable=False),
    UniqueConstraint("owner", "title"))
publications = Table("publications", metadata,
    Column("id", String(36), primary_key=True), Column("rfq_id", ForeignKey("rfqs.id"), nullable=False, index=True),
    Column("owner", ForeignKey("users.id"), nullable=False), Column("status", String(16), nullable=False),
    Column("data", JSON, nullable=False))
quotations = Table("quotations", metadata,
    Column("id", String(36), primary_key=True), Column("publication_id", ForeignKey("publications.id"), nullable=False),
    Column("contractor", ForeignKey("users.id"), nullable=False), Column("status", String(16), nullable=False),
    Column("version", Integer, nullable=False), Column("data", JSON, nullable=False),
    UniqueConstraint("publication_id", "contractor"))
admin_events = Table('admin_events', metadata,
    Column('id', String(36), primary_key=True), Column('actor', ForeignKey('users.id'), nullable=False),
    Column('created_at', String(40), nullable=False), Column('action', String(40), nullable=False),
    Column('target_table', String(40), nullable=False), Column('target_id', String(36), nullable=False),
    Column('details', JSON, nullable=False))


def timestamp():
    return datetime.now(timezone.utc).isoformat()

# using sqlalchemy library to configure database connection
def open_database(url):
    options = {"connect_args": {"check_same_thread": False, "timeout": 15}} if url.startswith("sqlite") else {}
    return create_engine(url, **options)


def initialize_database(engine):
    metadata.create_all(engine)
    columns = {column['name'] for column in inspect(engine).get_columns('users')}
    # using begin() in this case because we're committing a change
    with engine.begin() as connection:
        if 'display_name' not in columns:
            connection.execute(text('ALTER TABLE users ADD COLUMN display_name VARCHAR(80)'))
        if 'is_active' not in columns:
            connection.execute(text('ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE'))


def get_record(engine, rfq_id, owner):
    # using connect() in this case because we're just selecting and don't need to alter the database at all
    with engine.connect() as connection:
        row = connection.execute(select(rfqs).where(rfqs.c.id == rfq_id, rfqs.c.owner == owner)).mappings().first()
    return {**row["data"], "version": row["version"]} if row and not row['data'].get('archived') else None


def list_records(engine, owner):
    with engine.connect() as connection:
        rows = connection.execute(select(rfqs).where(rfqs.c.owner == owner)).mappings().all()
    return sorted([{**row["data"], "version": row["version"]} for row in rows if not row['data'].get('archived')], key=lambda item: item["updated_at"], reverse=True)


def insert_record(engine, record):
    with engine.begin() as connection:
        connection.execute(rfqs.insert().values(id=record["id"], owner=record["owner"],
            title=record["title"].casefold(), version=1, data=record))
    return {**record, "version": 1}


def save_record(engine, record):
    version = record["version"]
    data = {key: value for key, value in record.items() if key != "version"}
    data["updated_at"] = timestamp()
    with engine.begin() as connection:
        result = connection.execute(rfqs.update().where(rfqs.c.id == record["id"], rfqs.c.owner == record["owner"],
            rfqs.c.version == version).values(data=data, version=version + 1))
        # if another process updated the row first, the version was incremented and the rowcount wouldn't match anymore
        if result.rowcount != 1:
            raise ValueError("The RFQ changed in another request. Reload before saving.")
    return {**data, "version": version + 1}


def recover_interrupted_jobs(engine):
    with engine.connect() as connection:
        rows = connection.execute(select(rfqs)).mappings().all()
    for row in rows:
        record = {**row["data"], "version": row["version"]}
        if record["processing"]["status"] == "running":
            record["processing"].update(status="failed", error="Server restarted during processing. Saved artifacts remain; retry starts a new run.")
            save_record(engine, record)


def publication_rows(engine, *, rfq_id=None, owner=None, open_only=False):
    query = select(publications, rfqs.c.data.label('rfq_data')).join(rfqs, rfqs.c.id == publications.c.rfq_id)
    if rfq_id is not None:
        query = query.where(publications.c.rfq_id == rfq_id)
    if owner is not None:
        query = query.where(publications.c.owner == owner)
    if open_only:
        query = query.where(publications.c.status == 'open')
    with engine.connect() as connection:
        rows = connection.execute(query).mappings().all()
    return sorted([{**row['data'], 'status':row['status'], 'vendor_selection':row['rfq_data'].get('vendor_selection')}
                   for row in rows if not row['rfq_data'].get('archived')], key=lambda row:row['published_at'], reverse=True)


def get_publication(engine, publication_id):
    with engine.connect() as connection:
        row = connection.execute(select(publications, rfqs.c.data.label('rfq_data')).join(rfqs, rfqs.c.id == publications.c.rfq_id).where(publications.c.id == publication_id)).mappings().first()
    return {**row['data'], 'status':row['status'], 'vendor_selection':row['rfq_data'].get('vendor_selection')} if row and not row['rfq_data'].get('archived') else None


def set_publication(engine, record, publication):
    """Publish an immutable snapshot or close it, atomically with the RFQ version."""
    with engine.begin() as connection:
        locked = connection.execute(rfqs.update().where(rfqs.c.id==record['id'],rfqs.c.owner==record['owner'],
            rfqs.c.version==record['version']).values(version=record['version']))
        if locked.rowcount!=1:
            raise ValueError('The RFQ changed. Reload before publishing.')
        current = connection.execute(select(rfqs.c.version,rfqs.c.data).where(rfqs.c.id == record['id'], rfqs.c.owner == record['owner'])).mappings().one()
        if current['version'] != record['version']:
            raise ValueError('The RFQ changed. Reload before publishing.')
        if current['data'].get('vendor_selection'):
            raise ValueError('A vendor is already confirmed for this RFQ.')
        active = connection.execute(select(publications).where(publications.c.rfq_id == record['id'], publications.c.status == 'open')).mappings().first()
        if publication and active and active['data']['fingerprint'] == publication['fingerprint']:
            return record
        connection.execute(publications.update().where(publications.c.rfq_id == record['id'], publications.c.status == 'open').values(status='closed'))
        if publication:
            connection.execute(publications.insert().values(id=publication['id'], rfq_id=record['id'], owner=record['owner'], status='open', data=publication))
        data = {key:value for key,value in record.items() if key != 'version'}
        data['updated_at'] = timestamp()
        data['history'] = [*data['history'], {'operation':'publish' if publication else 'close_publication', 'at':data['updated_at']}]
        saved = connection.execute(rfqs.update().where(rfqs.c.id == record['id'], rfqs.c.owner == record['owner'], rfqs.c.version == record['version']).values(data=data, version=record['version']+1))
        if saved.rowcount != 1:
            raise ValueError('The RFQ changed. Reload before publishing.')
    return {**data, 'version':record['version']+1}


def confirm_vendor(engine, record, selection, artifact_name):
    """Commit one winner and close bidding in the same transaction."""
    with engine.begin() as connection:
        locked = connection.execute(rfqs.update().where(rfqs.c.id==record['id'],rfqs.c.owner==record['owner'],
            rfqs.c.version==record['version']).values(version=record['version']))
        if locked.rowcount!=1:
            raise ValueError('The RFQ changed. Reload before confirming the vendor.')
        stored = connection.execute(select(rfqs.c.data).where(rfqs.c.id==record['id'])).scalar_one()
        if stored.get('vendor_selection'):
            raise ValueError('A vendor is already confirmed for this RFQ.')
        if selection.get('status')!='vendor_confirmed' or selection['confirmed_by']['id']!=record['owner']:
            raise ValueError('Vendor confirmation requires the RFQ owner.')
        published = connection.execute(select(publications).where(publications.c.rfq_id==record['id'],publications.c.owner==record['owner'])).mappings().all()
        latest = max(published,key=lambda row:row['data']['published_at']) if published else None
        if not latest or selection['publication_id']!=latest['id'] or selection['rfq_id']!=record['id']:
            raise ValueError('Select a vendor for the latest published RFQ version.')
        quote = connection.execute(select(quotations).where(quotations.c.id==selection['quotation_id'],
            quotations.c.publication_id==latest['id'],quotations.c.status=='submitted')).mappings().first()
        if quote is None or quote['data']['offer']!=selection['offer']:
            raise ValueError('The submitted offer changed. Compare quotations again.')
        receipt = {**selection,'contractor_id':quote['contractor']}
        data = {key:value for key,value in stored.items() if key!='version'}
        data.update(vendor_selection=receipt,business_status='Vendor confirmed',updated_at=timestamp())
        data['artifacts'] = {**data['artifacts'],'selection':artifact_name}
        data['processing'] = {**data['processing'],'stage':'vendor_confirmed'}
        data['history'] = [*data['history'],{'operation':'confirm_vendor','at':selection['confirmed_at'],
                                          'actor_user_id':selection['confirmed_by']['id'],'quotation_id':selection['quotation_id']}]
        connection.execute(publications.update().where(publications.c.rfq_id==record['id'],publications.c.status=='open').values(status='closed'))
        connection.execute(rfqs.update().where(rfqs.c.id==record['id']).values(data=data,version=record['version']+1))
    return {**data,'version':record['version']+1}


def quotation_rows(engine, *, publication_id=None, contractor=None, rfq_id=None, submitted_only=False):
    query = select(quotations, users.c.display_name, users.c.username).join(users, users.c.id == quotations.c.contractor)
    if rfq_id is not None:
        query = query.join(publications, publications.c.id == quotations.c.publication_id).where(publications.c.rfq_id == rfq_id)
    if publication_id is not None:
        query = query.where(quotations.c.publication_id == publication_id)
    if contractor is not None:
        query = query.where(quotations.c.contractor == contractor)
    if submitted_only:
        query = query.where(quotations.c.status == 'submitted')
    with engine.connect() as connection:
        rows = connection.execute(query).mappings().all()
    return [{**row['data'], 'id':row['id'], 'publication_id':row['publication_id'], 'version':row['version'],
             'status':row['status'], 'contractor_name':row['display_name'] or row['username']} for row in rows]


def save_quotation(engine, publication_id, contractor, data, version):
    with engine.begin() as connection:
        # lock the open publication before writing, including on sqlite
        opened = connection.execute(publications.update().where(publications.c.id == publication_id, publications.c.status == 'open').values(status='open'))
        if opened.rowcount != 1:
            raise ValueError('This RFQ version is closed. Choose an available RFQ.')
        row = connection.execute(select(quotations).where(quotations.c.publication_id == publication_id, quotations.c.contractor == contractor)).mappings().first()
        if (row['version'] if row else 0) != version:
            raise ValueError('The quotation changed. Reload before saving.')
        if row and row['status'] == 'submitted':
            raise ValueError('This quotation has already been submitted.')
        if row:
            connection.execute(quotations.update().where(quotations.c.id == row['id']).values(data=data, status=data['status'], version=version+1))
        else:
            connection.execute(quotations.insert().values(id=data['id'], publication_id=publication_id, contractor=contractor,
                status=data['status'], version=1, data=data))
