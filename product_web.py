"""Bounded retrieval of public HTTPS product pages and approved image formats."""
import base64
import concurrent.futures
import http.client
from html.parser import HTMLParser
import ipaddress
import re
import socket
import ssl
import threading
import time
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
import zlib

PAGE_LIMIT = 1024 * 1024
IMAGE_LIMIT = 1024 * 1024
MAX_IMAGES = 2
_MAX_TEXT = 24000
_DNS_WORKERS = concurrent.futures.ThreadPoolExecutor(max_workers=4)
_DNS_SLOTS = threading.BoundedSemaphore(4)
_CHARSETS = {'utf-8':'utf-8', 'utf8':'utf-8', 'gbk':'gb18030', 'gb2312':'gb18030',
             'gb18030':'gb18030', 'big5':'big5', 'iso-8859-1':'latin-1', 'windows-1252':'cp1252'}


def public_url(raw):
    if not isinstance(raw, str) or len(raw) > 2048 or any(c.isspace() or ord(c)<32 or c=='\\' for c in raw):
        raise ValueError('网址格式不正确')
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or '').rstrip('.').encode('idna').decode('ascii').lower()
        port = parts.port
    except (ValueError, UnicodeError):
        raise ValueError('网址格式不正确') from None
    if parts.scheme != 'https' or parts.username is not None or parts.password is not None or port not in (None,443):
        raise ValueError('在线读取仅支持使用标准 HTTPS 的公开商品网页')
    labels = host.split('.')
    if (len(host)>253 or len(labels)<2 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', x) for x in labels)
            or not re.fullmatch(r'(?:[a-z]{2,63}|xn--[a-z0-9-]+)', labels[-1])
            or labels[-1] in {'localhost','local','internal','lan','home','test','onion','invalid'}):
        raise ValueError('请输入公开站点的域名')
    standard = urlunsplit(('https', host, quote(parts.path or '/', safe="/%:@!$&'()*+,;=-._~"),
                       quote(parts.query,safe="/?%:@!$&'()*+,;=-._~"), ''))
    if len(standard)>2048:
        raise ValueError('网址超过 2048 字符')
    return standard


def public_addresses(host):
    if not _DNS_SLOTS.acquire(blocking=False):
        raise ValueError('在线读取请求较多，请稍后重试')
    try:
        future = _DNS_WORKERS.submit(socket.getaddrinfo, host+'.', 443, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except BaseException:
        _DNS_SLOTS.release()
        raise
    future.add_done_callback(lambda _: _DNS_SLOTS.release())
    try:
        answers = future.result(timeout=3)
    except (OSError, concurrent.futures.TimeoutError):
        raise ValueError('无法解析网页所在的公开站点') from None
    return checked_addresses(answers)


def checked_addresses(answers):
    public = []
    for family, _, _, _, addr in answers:
        address = ipaddress.ip_address(addr[0])
        if (not address.is_global or address.is_multicast or address.is_reserved
                or family not in (socket.AF_INET,socket.AF_INET6)
                or (address.version==6 and (address not in ipaddress.ip_network('2000::/3')
                    or address in ipaddress.ip_network('2001::/23') or address in ipaddress.ip_network('2002::/16')
                    or address in ipaddress.ip_network('3fff::/20')))
                or (address.version==4 and (address in ipaddress.ip_network('192.0.0.0/24')
                    or address in ipaddress.ip_network('192.88.99.0/24')))):
            raise ValueError('站点地址不在允许读取的公网范围')
        public.append((family, addr))
    if not public:
        raise ValueError('站点未返回可用的公网地址')
    return list(dict.fromkeys(public))


class PublicHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        family, sockaddr = self.address
        raw = socket.socket(family,socket.SOCK_STREAM)
        try:
            raw.settimeout(self.timeout)
            raw.connect(sockaddr)
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def finish_socket(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def fetch_one(url, limit, deadline, accept):
    parts = urlsplit(url)
    addresses = public_addresses(parts.hostname)
    for address in addresses[:2]:
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise ValueError('网页读取超时，请稍后重试或手工摘录')
        conn = PublicHTTPS(parts.hostname,address,min(3.5,remaining))
        response = timer = None
        try:
            path = parts.path + ('?' + parts.query if parts.query else '')
            conn.request('GET', path, headers={'Accept':accept,'Accept-Encoding':'identity',
                         'User-Agent':'HexuERP-Materials/2.0','Connection':'close'})
            # Stop a slow peer even while the HTTP parser is waiting for a header.
            timer = threading.Timer(max(0, deadline-time.monotonic()), finish_socket, args=(conn.sock,))
            timer.daemon = True
            timer.start()
            response = conn.getresponse()
            meta = {k.lower():v for k,v in response.getheaders()}
            code = response.status
            if code != 200:
                return code,meta,b''
            announced = meta.get('content-length')
            if announced is not None and (not announced.isdigit() or len(announced)>12 or int(announced)>limit):
                raise ValueError('网页或配图超过大小限制')
            body = bytearray()
            while len(body)<=limit and time.monotonic()<deadline:
                part = response.read1(min(65536, limit-len(body)+1))
                if not part:
                    break
                body.extend(part)
            if len(body)>limit or time.monotonic()>=deadline:
                raise ValueError('资料过大或读取超时')
            if announced and len(body)!=int(announced):
                raise ValueError('网页传输不完整')
            encoding = meta.get('content-encoding','identity').lower().strip()
            if encoding=='gzip':
                inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
                body = inflater.decompress(bytes(body),limit+1)
                if not inflater.eof or inflater.unused_data or len(body)>limit:
                    raise ValueError('网页压缩内容过大或不完整')
            elif encoding not in ('','identity'):
                raise ValueError('站点返回的内容编码暂不支持')
            return code,meta,bytes(body)
        except (OSError, http.client.HTTPException, zlib.error):
            continue
        finally:
            if timer is not None:
                timer.cancel()
            if response is not None:
                response.close()
            conn.close()
    raise ValueError('未能从该 HTTPS 站点读取资料，请稍后重试或手工摘录')


def retrieve(raw, limit, deadline, accept, transport):
    url = public_url(raw)
    seen = set()
    for _ in range(4):
        if url in seen or time.monotonic() >= deadline:
            break
        seen.add(url)
        code, headers, content = transport(url,limit,deadline,accept)
        if code==200:
            if len(content)>limit:
                raise ValueError('资料超过大小限制')
            return url,headers.get('content-type',''),content
        if code not in {301,302,303,307,308} or not headers.get('location'):
            raise ValueError('站点未提供该公开资料（HTTP %d）' % code)
        url = public_url(urljoin(url,headers['location']))
    raise ValueError('网页跳转过多或响应超时')


class Page(HTMLParser):
    ignored = {'head','script','style','noscript','template','svg','nav','footer','iframe','form'}
    breaks = {'p','div','li','main','article','section','tr','br','h1','h2','h3','h4','dd','dt','ul','ol'}
    voids = {'br','img','input','meta','link','area','base','source','embed','track','wbr','param','hr','col'}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[]
        self.skip=self.main=self.in_title=0
        self.title=[]
        self.meta={}
        self.parts=[]
        self.primary=[]
        self.images=[]
        self.nodes=0

    def handle_starttag(self, tag, attrs):
        self.nodes+=1
        if self.nodes>18000 or len(self.stack)>150:
            raise ValueError('网页结构过大，建议手工摘录所需段落')
        a=dict(attrs)
        ignored = tag in self.ignored or 'hidden' in a or a.get('aria-hidden')=='true'
        primary = tag in ('main','article')
        if tag not in self.voids:
            self.stack.append((tag,ignored,primary))
            self.skip+=ignored
            self.main+=primary
            self.in_title+=(tag=='title')
        if tag=='meta':
            k=(a.get('property') or a.get('name') or '').lower()
            if k in {'og:title','og:description','description','og:image','og:image:secure_url','twitter:image'} and a.get('content'):
                self.meta.setdefault(k,a['content'].strip()[:2048])
        elif tag=='img' and not self.skip and not ignored and len(self.images)<35:
            src = a.get('data-src') or a.get('data-original') or a.get('src') or ''
            if src and not src.startswith('data:'):
                alt=(a.get('alt') or '').strip()[:120]
                if not re.search(r'(logo|icon|sprite|avatar|二维码)',src+' '+alt,re.I):
                    self.images.append((2 if self.main else (1 if alt else 0), src,alt))
        if tag in self.breaks and not self.skip:
            self.append('\n')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag,attrs)
        if tag not in self.voids:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in self.voids:
            return
        for index in range(len(self.stack)-1,-1,-1):
            if self.stack[index][0]==tag:
                while len(self.stack)>index:
                    name,ignored,primary=self.stack.pop()
                    self.skip-=ignored
                    self.main-=primary
                    self.in_title-=(name=='title')
                break
        if tag in self.breaks and not self.skip:
            self.append('\n')

    def append(self,text):
        self.parts.append(text)
        if self.main:
            self.primary.append(text)

    def handle_data(self,data):
        if self.in_title:
            self.title.append(data)
        if not self.skip:
            self.append(re.sub(r'\s+',' ',data))


def extract(raw,mime):
    charset = re.search(r'charset\s*=\s*["\']?([\w-]+)', mime+' '+raw[:3072].decode('ascii','ignore'),re.I)
    enc=_CHARSETS.get(charset.group(1).lower(),'utf-8') if charset else 'utf-8'
    page=Page()
    try:
        page.feed(raw.decode(enc,errors='replace'))
        page.close()
    except (AssertionError,UnicodeError):
        raise ValueError('网页文本结构无法解析，可手工摘录') from None
    def paragraphs(parts):
        result=[]
        for line in ''.join(parts).splitlines():
            clean=re.sub(r'\s+',' ',line).strip()
            if clean and (not result or clean!=result[-1]):
                result.append(clean)
        return '\n'.join(result).strip()
    title=page.meta.get('og:title') or re.sub(r'\s+',' ',''.join(page.title)).strip()
    content=paragraphs(page.primary) or paragraphs(page.parts)
    description=page.meta.get('og:description') or page.meta.get('description','')
    if description and description not in content:
        content=description+'\n'+content
    pictures=[(page.meta[k],title) for k in ('og:image:secure_url','og:image','twitter:image') if page.meta.get(k)]
    pictures.extend((u,label) for _,u,label in sorted(page.images,key=lambda x:-x[0]))
    return title[:160],content.strip()[:_MAX_TEXT],pictures


def preview(url, include_images, validate_image, transport=None):
    if type(include_images) is not bool:
        raise ValueError('图片选项无效')
    transport = transport or fetch_one
    requested=public_url(url)
    deadline=time.monotonic()+14
    final,mime,raw=retrieve(requested,PAGE_LIMIT,deadline,'text/html,application/xhtml+xml',transport)
    if mime.split(';')[0].strip().lower() not in {'text/html','application/xhtml+xml'}:
        raise ValueError('链接未返回 HTML 商品网页')
    title,content,candidates=extract(raw,mime)
    images=[]
    attempted=set()
    for src,alt in candidates if include_images else ():
        if len(images)>=MAX_IMAGES or len(attempted)>=3 or time.monotonic()>=deadline:
            break
        try:
            pointer=public_url(urljoin(final,src))
            if pointer in attempted:
                continue
            attempted.add(pointer)
            end,typ,blob=retrieve(pointer,IMAGE_LIMIT,deadline,'image/png,image/jpeg,image/webp',transport)
            typ=typ.split(';')[0].strip().lower()
            if typ not in {'image/jpeg','image/png','image/webp'} or validate_image(blob)!=typ:
                continue
            images.append({'url':end,'title':(alt or title or '网页商品图')[:120],
                           'mime':typ,'base64':base64.b64encode(blob).decode('ascii')})
        except ValueError:
            continue
    if not content and not images:
        raise ValueError('未提取到正文或商品图。请粘贴网页摘录或上传品牌原件')
    return {'url':final,'requested_url':requested,'title':title or urlsplit(final).hostname,
            'content':content,'images':images,'image_note':'未读取到可用配图' if include_images and not images else ''}
