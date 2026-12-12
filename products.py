"""SKU materials, internal notes and versioned poster copy. The caller owns transactions."""
import base64
import binascii
import hashlib
from datetime import datetime, timedelta, timezone
import io
import json
import posixpath
import re
import sqlite3
import struct
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
import zipfile
import zlib

import product_ppt
import product_web
import trade

MAX_IMAGE = 4 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
MAX_TEXT = 24000
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS product_library (
        sku TEXT PRIMARY KEY, name TEXT NOT NULL, brand TEXT NOT NULL, updated TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS product_edits (
        sku TEXT NOT NULL REFERENCES product_library(sku), revision INTEGER NOT NULL,
        old_name TEXT NOT NULL, new_name TEXT NOT NULL, old_brand TEXT NOT NULL, new_brand TEXT NOT NULL,
        actor TEXT NOT NULL, changed_at TEXT NOT NULL, PRIMARY KEY(sku,revision))""",
    """CREATE TABLE IF NOT EXISTS product_sources (
        id INTEGER PRIMARY KEY, sku TEXT NOT NULL REFERENCES product_library(sku),
        kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL DEFAULT '', mime TEXT NOT NULL DEFAULT '', blob BLOB, created TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS product_sources_sku ON product_sources(sku, id)""",
    """CREATE TABLE IF NOT EXISTS product_draft_reviews (
        draft_id INTEGER PRIMARY KEY REFERENCES product_drafts(id), approved_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS product_web_sources (
        sku TEXT NOT NULL REFERENCES product_library(sku), digest TEXT NOT NULL, page_id INTEGER NOT NULL REFERENCES product_sources(id),
        requested_url TEXT NOT NULL, UNIQUE(sku,digest))""",
    """CREATE TABLE IF NOT EXISTS product_web_images (
        image_id INTEGER PRIMARY KEY REFERENCES product_sources(id),
        page_id INTEGER NOT NULL REFERENCES product_sources(id))""",
    """CREATE TABLE IF NOT EXISTS product_drafts (
        id INTEGER PRIMARY KEY, sku TEXT NOT NULL REFERENCES product_library(sku),
        version INTEGER NOT NULL, snapshot TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(sku,version))""",
)


def init(db):
    for statement in SCHEMA:
        db.execute(statement)


def stamp():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')


def seed(db):
    products = [('TEA-001', '冷萃茉莉茶'), ('OAT-001', '原味燕麦脆'), ('COF-001', '挂耳咖啡'), ('SKN-001', '山茶护手霜')]
    for sku, name in products:
        db.execute('INSERT OR IGNORE INTO product_library VALUES (?,?,?,?)', (sku, name, '', stamp()))
    existing = db.execute("SELECT 1 FROM product_sources WHERE sku='TEA-001' AND title='开团笔记示例'").fetchone()
    if not existing:
        add_source(db, 'TEA-001', 'note', '开团笔记示例', '演示笔记。出图前请复核规格、活动时间和团价，再保存本次活动的版本。')


def field(data, key, limit, required=False):
    value = data.get(key, '')
    if not isinstance(value, str) or len(value.strip()) > limit or '\0' in value:
        raise ValueError('字段格式或长度错误：' + key)
    value = value.strip()
    if required and not value:
        raise ValueError('请填写必填字段：' + key)
    return value


def require_product(db, sku):
    row = db.execute('SELECT * FROM product_library WHERE sku=?', (sku,)).fetchone()
    if not row:
        raise ValueError('请先建立该 SKU 的商品档案')
    return dict(row)


class EditConflict(ValueError):
    """A newer edit must be reviewed before changing the same product."""


def edit_product(db, product, data):
    if 'brand' not in data or set(data) - {'sku','name','brand','expected_revision','_actor'}:
        raise ValueError('请仅提交商品名称、品牌、SKU 和原版本号')
    name = field(data, 'name', 160, True)
    brand = field(data, 'brand', 100)
    actor = field(data, '_actor', 64, True)
    expected = trade.integer(data.get('expected_revision'), '原版本号')
    sku = product['sku']
    last = db.execute('SELECT revision,actor FROM product_edits WHERE sku=? ORDER BY revision DESC LIMIT 1',
                      (sku,)).fetchone()
    revision = last['revision'] if last else 0
    same = name == product['name'] and brand == product['brand']
    if revision != expected:
        if same and expected + 1 == revision and last['actor'] == actor:
            return {'sku':sku,'revision':revision}
        raise EditConflict('该档案已被修改，请重新载入档案后核对再保存')
    if not same:
        now = stamp()
        revision += 1
        db.execute('''INSERT INTO product_edits(sku,revision,old_name,new_name,old_brand,new_brand,actor,changed_at)
                      VALUES(?,?,?,?,?,?,?,?)''', (sku,revision,product['name'],name,product['brand'],brand,actor,now))
        db.execute('UPDATE product_library SET name=?,brand=?,updated=? WHERE sku=?',(name,brand,now,sku))
    return {'sku':sku,'revision':revision}


def add_source(db, sku, kind, title, content='', url='', mime='', blob=None):
    now = stamp()
    cur = db.execute("""INSERT INTO product_sources(sku,kind,title,content,url,mime,blob,created)
                        VALUES (?,?,?,?,?,?,?,?)""", (sku, kind, title, content, url, mime, blob, now))
    db.execute('UPDATE product_library SET updated=? WHERE sku=?', (now, sku))
    return {'id': cur.lastrowid}


def source_url(value):
    try:
        url = urlsplit(value)
        if (url.scheme not in {'https', 'http'} or not url.hostname or url.username is not None
                or url.password is not None or '\\' in value or any(c.isspace() or ord(c) < 32 for c in value)):
            raise ValueError
        _ = url.port
    except ValueError:
        raise ValueError('请输入完整的 HTTP 或 HTTPS 资料链接')
    return value


def deck_xml(deck, part):
    if deck.getinfo(part).file_size > 2 * 1024 * 1024:
        raise ValueError('幻灯片 XML 过大')
    xml = deck.read(part).decode('utf-8-sig')
    if '\0' in xml or '<!doctype' in xml.lower() or '<!entity' in xml.lower():
        raise ValueError('不支持带外部声明的幻灯片')
    return ET.fromstring(xml)


def ordered_slides(deck, paths, slides):
    # PowerPoint retains its original part names after the user reorders the deck.
    manifest = 'ppt/_rels/presentation.xml.rels'
    if manifest not in paths:
        return [info.filename for _,info in sorted(slides)]
    relationships = {}
    for entry in deck_xml(deck,manifest):
        target = entry.get('Target','')
        if entry.get('TargetMode') == 'External' or not entry.get('Type','').endswith('/slide'):
            continue
        path = posixpath.normpath(posixpath.join('ppt',target)).lstrip('/')
        relationships[entry.get('Id','')] = path
    result = []
    allowed = {info.filename for _,info in slides}
    for entry in deck_xml(deck,'ppt/presentation.xml').iter():
        if entry.tag.rsplit('}',1)[-1] == 'sldId':
            rel_id = next((v for k,v in entry.attrib.items() if k.startswith('{') and k.endswith('}id')), None)
            if rel_id not in relationships or relationships[rel_id] not in allowed:
                raise ValueError('PPTX 页序引用缺少对应幻灯片')
            result.append(relationships[rel_id])
    if not result or len(result) != len(set(result)):
        raise ValueError('PPTX 缺少有效的幻灯片顺序')
    return result


def slides_text(blob):
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as deck:
            entries = deck.infolist()
            if len(entries) > 2000 or sum(i.file_size for i in entries) > 64 * 1024 * 1024:
                raise ValueError('PPTX 解压后过大，请拆分后上传')
            paths = {i.filename for i in entries}
            if len(paths) != len(entries) or 'ppt/presentation.xml' not in paths or '[Content_Types].xml' not in paths:
                raise ValueError('文件缺少有效的 PPTX 目录')
            slides = []
            for info in entries:
                match = re.fullmatch(r'ppt/slides/slide([1-9][0-9]{0,5})\.xml', info.filename)
                if match:
                    slides.append((int(match[1]), info))
            if not slides or len(slides) > 250:
                raise ValueError('PPTX 需包含 1 到 250 张幻灯片')
            chunks = []
            for number, part in enumerate(ordered_slides(deck,paths,slides),1):
                node = deck_xml(deck,part)
                if node.get('show') in {'0','false'}:
                    continue
                paragraphs = []
                ns = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
                for paragraph in node.iter(ns + 'p'):
                    segment = ''.join(t.text or '' for t in paragraph.iter(ns + 't')).strip()
                    if segment:
                        paragraphs.append(segment)
                if paragraphs:
                    chunks.append('第 %s 页\n%s' % (number, '\n'.join(paragraphs)))
                if sum(map(len, chunks)) >= MAX_TEXT:
                    break
            return '\n\n'.join(chunks)[:MAX_TEXT]
    except (zipfile.BadZipFile, ET.ParseError, UnicodeError, RuntimeError, NotImplementedError, OSError, EOFError) as exc:
        raise ValueError('无法读取 PPTX，请确认文件完整且未加密') from exc


def image_type(blob):
    if blob.startswith(b'\x89PNG\r\n\x1a\n') and blob[12:16] == b'IHDR' and len(blob) >= 33 and b'IEND' in blob[-16:]:
        cursor = 8
        has_pixels = False
        complete = False
        view = memoryview(blob)
        while cursor <= len(blob)-12:
            size = int.from_bytes(view[cursor:cursor+4], 'big')
            end = cursor+8+size
            if end+4 > len(blob):
                break
            kind = blob[cursor+4:cursor+8]
            checksum = int.from_bytes(view[end:end+4], 'big')
            if zlib.crc32(view[cursor+4:end]) & 0xffffffff != checksum:
                raise ValueError('PNG 图片校验失败，请重新导出')
            if kind == b'IHDR' and (cursor != 8 or size != 13):
                raise ValueError('PNG 图像头无效')
            if kind == b'acTL':
                raise ValueError('请选择静态商品图片')
            if kind == b'IDAT' and size > 0:
                has_pixels = True
            cursor = end+4
            if kind == b'IEND':
                complete = size == 0 and cursor == len(blob)
                break
        if not complete or not has_pixels:
            raise ValueError('PNG 图片内容不完整')
        width, height = struct.unpack('>II', blob[16:24])
        mime = 'image/png'
    elif blob.startswith(b'\xff\xd8') and blob.endswith(b'\xff\xd9'):
        cursor = 2
        width = height = 0
        while cursor + 4 < len(blob) and blob[cursor] == 0xff:
            code = blob[cursor + 1]
            if code == 0xff:
                cursor += 1
                continue
            size = int.from_bytes(blob[cursor+2:cursor+4], 'big')
            if size < 2 or cursor + 2 + size > len(blob):
                break
            if code in {0xc0, 0xc1, 0xc2} and size >= 8:
                height, width = struct.unpack('>HH', blob[cursor+5:cursor+9])
                break
            cursor += 2 + size
        mime = 'image/jpeg'
    elif len(blob)>=30 and blob[:4]==b'RIFF' and blob[8:12]==b'WEBP' and int.from_bytes(blob[4:8], 'little')+8==len(blob):
        cursor = 12
        has_pixels = False
        while cursor <= len(blob)-8:
            kind = blob[cursor:cursor+4]
            size = int.from_bytes(blob[cursor+4:cursor+8],'little')
            if kind in {b'ANIM',b'ANMF'}:
                raise ValueError('请选择静态商品图片')
            has_pixels |= kind in {b'VP8 ',b'VP8L'} and size >= 5
            cursor += 8+size+(size%2)
        if cursor != len(blob) or not has_pixels:
            raise ValueError('WebP 图片内容不完整')
        codec=blob[12:16]
        if codec==b'VP8X':
            width=1+int.from_bytes(blob[24:27],'little')
            height=1+int.from_bytes(blob[27:30],'little')
        elif codec==b'VP8L' and blob[20]==0x2f:
            bits=int.from_bytes(blob[21:25],'little')
            width=1+(bits&0x3fff)
            height=1+((bits>>14)&0x3fff)
        elif codec==b'VP8 ' and blob[23:26]==bytes.fromhex('9d012a'):
            width,height=struct.unpack('<HH',blob[26:30])
            width,height=width&0x3fff,height&0x3fff
        else:
            raise ValueError('WebP 图片格式无效')
        mime='image/webp'
    else:
        raise ValueError('请选择 PNG、JPEG、WebP 或受支持的 PowerPoint 原件')
    if width < 1 or height < 1 or max(width, height) > 12000 or width * height > 24000000:
        raise ValueError('图片无效或像素过大')
    return mime


def upload(db, data, sku, start_write=None):
    title = field(data, 'filename', 160, True)
    deck_file=title.lower().endswith(('.pptx','.ppt'))
    limit=MAX_FILE if deck_file else MAX_IMAGE
    encoded = field(data, 'base64', 4 * ((limit + 2) // 3), True)
    try:
        raw = base64.b64decode(encoded, validate=True)
    except binascii.Error as exc:
        raise ValueError('文件内容编码无效') from exc
    if not raw or len(raw)>limit:
        raise ValueError('演示文稿上限为 16 MiB，独立图片上限为 4 MiB')
    images = []
    if title.lower().endswith('.ppt'):
        kind, mime = 'ppt', 'application/vnd.ms-powerpoint'
        assets = []
        content = product_ppt.slides_text(raw, validate_image=image_type, images=assets)
        for number, (image_mime, media) in enumerate(assets,1):
            suffix = '.png' if image_mime == 'image/png' else '.jpg'
            images.append((title[:72] + ' · 图片' + str(number) + suffix,image_mime,media))
    elif title.lower().endswith('.pptx'):
        mime = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
        kind, content = 'pptx', slides_text(raw)
        # Import a bounded selection of the original deck's images as optional poster assets.
        total = 0
        with zipfile.ZipFile(io.BytesIO(raw)) as deck:
            for info in deck.infolist():
                match = re.fullmatch(r'ppt/media/([a-zA-Z0-9_.-]{1,80}\.(?:png|jpe?g))', info.filename, re.I)
                if not match or info.file_size > 2 * 1024 * 1024 or total + info.file_size > MAX_FILE:
                    continue
                try:
                    media = deck.read(info)
                    image_mime = image_type(media)
                except (ValueError, zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError):
                    continue
                images.append((title[:72] + ' · ' + match[1],image_mime,media))
                total += info.file_size
                if len(images) == 8:
                    break
    else:
        kind, mime, content = 'image', image_type(raw), ''
    if start_write:
        start_write()
        require_product(db,sku)
    result = add_source(db,sku,kind,title,content,mime=mime,blob=raw)
    for label, image_mime, image in images:
        add_source(db,sku,'image',label,mime=image_mime,blob=image)
    if kind in ('ppt','pptx'):
        result['imported_images'] = len(images)
    return result


def save_web(db, sku, data):
    """Persist only the reviewed page content; this endpoint makes no network calls."""
    title = field(data, 'title', 160, True)
    content = field(data, 'content', MAX_TEXT)
    url = product_web.public_url(field(data, 'url', 2048, True))
    requested = product_web.public_url(field(data, 'requested_url', 2048) or url)
    assets = data.get('images', [])
    if not isinstance(assets, list) or len(assets)>product_web.MAX_IMAGES:
        raise ValueError('最多保存两张网页配图')
    if not content and not assets:
        raise ValueError('请先选择需要保存的网页文字或图片')
    images=[]
    for asset in assets:
        if not isinstance(asset,dict):
            raise ValueError('网页图片格式无效')
        encoded=field(asset, 'base64', 4*((product_web.IMAGE_LIMIT+2)//3), True)
        try:
            raw=base64.b64decode(encoded, validate=True)
        except binascii.Error:
            raise ValueError('网页图片编码有误') from None
        if not 0<len(raw)<=product_web.IMAGE_LIMIT:
            raise ValueError('单张网页图片超过大小上限')
        images.append((product_web.public_url(field(asset,'url',2048,True)),
                       field(asset,'title',120) or title[:120], image_type(raw), raw))
    identity=[url, requested, title, content, [(u,t,hashlib.sha256(b).hexdigest()) for u,t,_,b in images]]
    digest=hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode('utf8')).hexdigest()
    old=db.execute('SELECT page_id FROM product_web_sources WHERE sku=? AND digest=?',(sku,digest)).fetchone()
    if old:
        return {'id':old[0],'images':len(images),'duplicate':True}
    page=add_source(db,sku,'link',title,content,url)['id']
    db.execute('INSERT INTO product_web_sources VALUES(?,?,?,?)',(sku,digest,page,requested))
    for u,t,m,b in images:
        ext={'image/jpeg':'.jpg','image/png':'.png','image/webp':'.webp'}[m]
        image=add_source(db,sku,'image',t+ext,url=u,mime=m,blob=b)['id']
        db.execute('INSERT INTO product_web_images VALUES(?,?)',(image,page))
    return {'id':page,'images':len(images),'duplicate':False}


def entry_id(value):
    if isinstance(value, bool) or not str(value).isascii() or not str(value).isdigit() or len(str(value)) > 15:
        raise ValueError('资料编号无效')
    return int(value)


def create_draft(db, data, product):
    sku = product['sku']
    snapshot = {'sku': sku, 'brand': product['brand'], 'product': product['name'],
                'title': field(data, 'title', 40, True), 'copy': field(data, 'copy', 160),
                'theme': field(data, 'theme', 15) or 'forest', 'group_code': field(data, 'group_code', 100)}
    snapshot['layout'] = field(data,'layout',15) or 'editorial'
    if snapshot['layout'] not in {'editorial','product'}:
        raise ValueError('海报版式无效')
    if snapshot['theme'] not in {'forest', 'sand', 'ink'}:
        raise ValueError('海报主题无效')
    for key, image in [('source_id', False), ('image_id', True)]:
        ref = data.get(key)
        snapshot[key] = None
        if ref is None or ref == '':
            continue
        item = db.execute('SELECT id,kind,title,url FROM product_sources WHERE id=? AND sku=?',
                          (entry_id(ref), sku)).fetchone()
        if not item or ((item['kind'] == 'image') != image):
            raise ValueError('资料与当前商品不匹配')
        snapshot[key] = item['id']
        if not image:
            snapshot['source_title'] = item['title']
            snapshot['source_url'] = item['url']
        else:
            snapshot['image_url'] = item['url']
    if snapshot['group_code']:
        import promotions
        group = db.execute("""SELECT g.name,g.starts_on,g.ends_on,g.mechanism,w.starts_at,w.ends_at,
                    i.retail_cents FROM tr_groups g JOIN tr_windows w ON w.group_code=g.code
                    JOIN tr_items i ON i.group_code=g.code WHERE g.code=? AND i.sku=?""",
                           (snapshot['group_code'], sku)).fetchone()
        if not group:
            raise ValueError('所选团次没有该商品，请重新选择')
        when = max(group['starts_at'], min(promotions.now(), group['ends_at']))
        record = db.execute("""SELECT * FROM tr_rules WHERE group_code=? AND sku=? AND effective_at<=?
                               ORDER BY effective_at DESC LIMIT 1""", (snapshot['group_code'], sku, when)).fetchone()
        rule = promotions.public(record) if record else {}
        public_rule=rule.get('public_summary') or ''
        snapshot.update(group=group['name'], starts_on=group['starts_on'], ends_on=group['ends_on'],
                        starts_at=group['starts_at'], ends_at=group['ends_at'], group_mechanism=group['mechanism'],
                        mechanism=public_rule or group['mechanism'], mechanism_version=rule.get('version'), mechanism_effective_at=rule.get('effective_at'),
                        retail_cents=group['retail_cents'])
    version = db.execute('SELECT COALESCE(MAX(version),0)+1 FROM product_drafts WHERE sku=?', (sku,)).fetchone()[0]
    cur = db.execute('INSERT INTO product_drafts(sku,version,snapshot,created) VALUES (?,?,?,?)',
                     (sku, version, json.dumps(snapshot, ensure_ascii=False), stamp()))
    return {'id': cur.lastrowid, 'version': version, 'snapshot': snapshot}


def api(db, method, path, data, query, *, start_write=None):
    path = path.rstrip('/') or '/'
    if method == 'GET' and path in {'/', '/list'}:
        term = field(query, 'q', 150)
        offset = trade.integer(query.get("offset",0),"偏移量")
        limit = trade.integer(query.get("limit",50),"每页行数",1,200)
        rows = db.execute("""SELECT p.*, (SELECT count(*) FROM product_sources s WHERE s.sku=p.sku) AS resources,
                (SELECT count(*) FROM product_drafts d WHERE d.sku=p.sku) AS drafts
                FROM product_library p WHERE ?='' OR instr(lower(p.sku || ' ' || p.name || ' ' || p.brand),lower(?))>0
                OR EXISTS (SELECT 1 FROM product_sources s WHERE s.sku=p.sku
                AND instr(lower(s.title || ' ' || s.content),lower(?))>0) ORDER BY p.sku LIMIT ? OFFSET ?""", (term,term,term,limit+1,offset))
        page = [dict(row) for row in rows]
        return {'rows':page[:limit], 'next_offset':offset+limit if len(page)>limit else None}
    if method == 'POST' and path in {'/', '/list'}:
        sku, name = field(data, 'sku', 100, True), field(data, 'name', 160, True)
        brand = field(data, 'brand', 100)
        try:
            db.execute('INSERT INTO product_library VALUES (?,?,?,?)', (sku, name, brand, stamp()))
        except sqlite3.IntegrityError as exc:
            raise ValueError('该 SKU 已存在') from exc
        return {'sku': sku}
    if method == 'GET' and path == '/asset':
        row = db.execute('SELECT title,mime,blob FROM product_sources WHERE id=? AND blob IS NOT NULL',
                         (entry_id(query.get('id')),)).fetchone()
        if not row:
            raise ValueError('文件不存在')
        return {'filename': row['title'], 'mime': row['mime'], 'base64': base64.b64encode(row['blob']).decode('ascii')}
    if (method, path) not in {('GET', '/detail'), ('POST', '/edit'), ('POST', '/notes'), ('POST', '/links'),
                              ('POST', '/assets'), ('POST', '/drafts'), ('POST','/web-preview'), ('POST','/web-save'), ('POST','/approve')}:
        raise ValueError('未知的商品资料操作')
    product = require_product(db, field(query if method == 'GET' else data, 'sku', 100, True))
    sku = product['sku']
    if path == '/edit':
        return edit_product(db, product, data)
    if method == 'GET':
        changes = [dict(row) for row in db.execute('''SELECT revision,old_name,new_name,old_brand,new_brand,actor,changed_at
                    FROM product_edits WHERE sku=? ORDER BY revision DESC LIMIT 20''',(sku,))]
        product['revision'] = changes[0]['revision'] if changes else 0
        cols = ('s.id,s.kind,s.title,s.content,s.url,s.mime,s.created,COALESCE(length(s.blob),0) AS size,'
                ' (SELECT i.page_id FROM product_web_images i WHERE i.image_id=s.id) AS page_id')
        rows = db.execute('SELECT ' + cols + ' FROM product_sources s WHERE sku=? ORDER BY id DESC', (sku,))
        drafts = db.execute('''SELECT d.id,d.version,d.snapshot,d.created,r.approved_at
            FROM product_drafts d LEFT JOIN product_draft_reviews r ON d.id=r.draft_id
            WHERE d.sku=? ORDER BY d.version DESC''', (sku,))
        return {'product': product, 'changes':changes, 'sources': [dict(row) for row in rows],
                'drafts': [dict(row, snapshot=json.loads(row['snapshot'])) for row in drafts]}
    if path == '/approve':
        draft=entry_id(data.get('draft_id'))
        if not db.execute('SELECT id FROM product_drafts WHERE sku=? AND id=?',(sku,draft)).fetchone():
            raise ValueError('海报版本与商品不匹配')
        db.execute('INSERT OR IGNORE INTO product_draft_reviews VALUES(?,?)',(draft,stamp()))
        return {'approved':True}
    if path == '/web-preview':
        if start_write:
            db.commit()  # Release the read snapshot before fetching remote content.
        return product_web.preview(field(data,'url',2048,True),data.get('include_images',True),image_type)
    if path == '/web-save':
        return save_web(db,sku,data)
    if path == '/assets':
        return upload(db, data, sku, start_write)
    if path == '/drafts':
        return create_draft(db, data, product)
    title = field(data, 'title', 160, True)
    content = field(data, 'content', MAX_TEXT, path == '/notes')
    url = source_url(field(data, 'url', 2000, True)) if path == '/links' else ''
    return add_source(db, sku, 'link' if url else 'note', title, content, url)
