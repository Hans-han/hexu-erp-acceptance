"""Exercise the material import and poster contract with deterministic offline fixtures."""
import base64
import socket
import sqlite3
import trade
import unittest
from unittest.mock import patch

import products
import product_web
from test_products import PNG


class WebMaterialsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        products.init(self.db)
        products.seed(self.db)
        self.page = 'https://brand.example.com/tea'
        self.asset = 'https://brand.example.com/product.png'
        self.raw = (f'<html><head><meta charset="gb2312"><title>茶礼</title><meta property="og:image" content="{self.asset}"></head>'
                    '<body><nav>网页导航</nav><main><h1>茉莉茶</h1><p>规格<span>十二袋</span></p>'
                    '<script>脚本内容</script></main><footer>页脚</footer></body></html>').encode('gb18030')
        self.links = []

    def call(self, method, path, arg):
        return products.api(self.db,method,path,arg if method=='POST' else {}, arg if method=='GET' else {})

    def transport(self,url,limit,deadline,accept):
        self.links.append(url)
        if url.endswith('/short'):
            return 302,{'location':'/tea'},b''
        if url == self.page:
            return 200,{'content-type':'text/html'}, self.raw
        return 200,{'content-type':'image/png'},PNG

    def test_review_save_and_immutable_source_provenance(self):
        with patch('product_web.fetch_one',side_effect=self.transport):
            draft=self.call('POST','/web-preview',{'sku':'TEA-001','url':'https://brand.example.com/short','include_images':True})
        self.assertEqual(draft['title'],'茶礼')
        self.assertEqual(draft['content'],'茉莉茶\n规格十二袋')
        self.assertEqual(self.links,['https://brand.example.com/short',self.page,self.asset])
        self.assertEqual(draft['images'][0]['url'],self.asset)
        self.assertEqual(len(self.call('GET','/detail',{'sku':'TEA-001'})['sources']),1)
        draft.update(sku='TEA-001',content='运营核对后的规格')
        with patch('product_web.fetch_one',side_effect=AssertionError('保存时不可重新请求外部网页')):
            ref=self.call('POST','/web-save',draft)
            again=self.call('POST','/web-save',draft)
        self.assertEqual(ref['id'],again['id'])
        self.assertTrue(again['duplicate'])
        detail=self.call('GET','/detail',{'sku':'TEA-001'})
        source=next(s for s in detail['sources'] if s['id']==ref['id'])
        picture=next(s for s in detail['sources'] if s['kind']=='image')
        self.assertEqual((picture['page_id'],picture['url']),(source['id'],self.asset))
        self.assertEqual(source['url'],self.page)
        self.assertEqual(self.call('GET','/list',{'q':'核对后的规格'})['rows'][0]['sku'],'TEA-001')
        old=self.call('POST','/drafts',{'sku':'TEA-001','title':'上新', 'layout':'product',
                                       'source_id':source['id'],'image_id':picture['id']})
        self.assertEqual((old['snapshot']['source_url'],old['snapshot']['image_url']),(self.page,self.asset))
        for _ in range(2):
            self.call('POST','/approve',{'sku':'TEA-001','draft_id':old['id']})
        self.assertTrue(self.call('GET','/detail',{'sku':'TEA-001'})['drafts'][0]['approved_at'])
        with self.assertRaises(ValueError):
            self.call('POST','/approve',{'sku':'COF-001','draft_id':old['id']})
        payload=self.call('GET','/asset',{'id':picture['id']})
        self.assertEqual(base64.b64decode(payload['base64']),PNG)

    def test_text_only_and_limits(self):
        no_image=product_web.preview(self.page,False,products.image_type,self.transport)
        self.assertEqual(self.links,[self.page])
        self.assertFalse(no_image['images'])
        for mime,body in [('image/png',PNG),('text/html',b'x'*(product_web.PAGE_LIMIT+1)),('text/html',b'<script></script>')]:
            with self.subTest(mime=mime,size=len(body)), self.assertRaises(ValueError):
                product_web.preview(self.page,True,products.image_type,lambda *args: (200,{'content-type':mime},body))
        bad=dict(sku='TEA-001',title='资料',content='规格',url=self.page,
                 images=[dict(url=self.asset,base64=base64.b64encode(b'unreadable').decode())])
        with self.assertRaises(ValueError):
            self.call('POST','/web-save',bad)
        self.assertEqual(self.db.execute('SELECT count(*) FROM product_web_sources').fetchone()[0],0)

    def test_only_checked_public_destinations(self):
        good=(socket.AF_INET,socket.SOCK_STREAM,0,'',('93.184.216.34',443))
        loop=(socket.AF_INET,socket.SOCK_STREAM,0,'',('127.0.0.1',443))
        self.assertEqual(product_web.checked_addresses([good,good]), [(socket.AF_INET,good[-1])])
        with self.assertRaises(ValueError):
            product_web.checked_addresses([good,loop])
        with self.assertRaises(ValueError):
            product_web.checked_addresses([])
        calls=[]
        def redirect(url,*args):
            calls.append(url)
            return 302,{'location':'http://brand.example.com/tea'}, b''
        with self.assertRaises(ValueError):
            product_web.preview(self.page,False,products.image_type,redirect)
        self.assertEqual(calls,[self.page])
        for value in ['http://brand.example.com', 'https://brand.example.com:8443/i','https://127.0.0.1/']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                product_web.public_url(value)

    def test_redirect_host_must_pass_dns_before_connect(self):
        good=(socket.AF_INET,socket.SOCK_STREAM,0,'',('93.184.216.34',443))
        private=(socket.AF_INET,socket.SOCK_STREAM,0,'',('10.0.0.4',443))
        with patch('product_web.socket.getaddrinfo',side_effect=[[good],[private]]) as resolver, patch('product_web.PublicHTTPS') as connection:
            response=connection.return_value.getresponse.return_value
            response.status=302
            response.getheaders.return_value=[('Location','https://archive.example.com/tea')]
            with self.assertRaisesRegex(ValueError,'公网'):
                product_web.preview(self.page,False,products.image_type)
            self.assertEqual(resolver.call_count,2)
            self.assertEqual(connection.call_count,1)
            self.assertEqual(connection.call_args.args[:2],('brand.example.com',(socket.AF_INET,good[-1])))

    def test_promo_snapshot_time_price_and_public_copy(self):
        trade.init(self.db)
        group = dict(code='D-1', name='茶团', client='客户', brand='品牌', mechanism='团级机制',
                     starts_at='2026-12-18T13:30:00', ends_at='2026-12-19T14:10:00',
                     items=[dict(sku='TEA-001', name='茶', warehouse='仓', kind='代发',
                                 retail_cents=3900, supply_cents=2500, cost_cents=1800)])
        trade.create_group(self.db, group)
        offer = dict(group_code='D-1', sku='TEA-001', effective_at=group['starts_at'],
                     rules=dict(free_ship_qty=2, shipping_payer='品牌', note='内部成本'))
        trade.api(self.db, 'POST', '/rules', offer, {})
        created=self.call('POST','/drafts',{'sku':'TEA-001','title':'冬日茶团','group_code':'D-1'})
        self.db.execute("UPDATE tr_items SET retail_cents=1 WHERE group_code='D-1'")
        self.db.execute("UPDATE tr_windows SET ends_at='2026-12-20T15:10:00' WHERE group_code='D-1'")
        trade.api(self.db, 'POST', '/rules', dict(offer, effective_at='2026-12-19T14:00:00',
                  rules=dict(free_ship_qty=4, shipping_payer='品牌')), {})
        frozen=self.call('GET','/detail',{'sku':'TEA-001'})['drafts'][0]['snapshot']
        self.assertEqual(frozen,created['snapshot'])
        self.assertEqual((frozen['retail_cents'],frozen['mechanism'],frozen['mechanism_version']), (3900,'满2件包邮',1))
        self.assertEqual(frozen['ends_at'],'2026-12-19T14:10:00')
