import base64
import io
import sqlite3
import unittest
import zipfile

import products
import trade


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQci0EAAE1AMmOzTk5AAAAAElFTkSuQmCC')


def deck(slide, image=False):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as file:
        file.writestr('[Content_Types].xml', '<Types/>')
        file.writestr('ppt/presentation.xml', '<presentation/>')
        file.writestr('ppt/slides/slide1.xml', slide)
        if image:
            file.writestr('ppt/media/image1.png', PNG)
    return out.getvalue()


class ProductTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        products.init(self.db)
        products.seed(self.db)

    def tearDown(self):
        self.db.close()

    def call(self, path, data=None, query=None):
        return products.api(self.db, 'POST' if data is not None else 'GET', path, data or {}, query or {})

    def test_search_immutable_draft_and_independent_skus(self):
        source = self.call('/notes', {'sku':'TEA-001','title':'规格复核','content':'分装 12 袋'})
        self.assertEqual([r['sku'] for r in self.call('/list', query={'q':'12 袋'})['rows']], ['TEA-001'])
        first = self.call('/drafts', {'sku':'TEA-001','title':'第一版','source_id':source['id']})
        second = self.call('/drafts', {'sku':'TEA-001','title':'改版'})
        self.assertEqual([first['version'],second['version']], [1, 2])
        result = self.call('/detail', query={'sku':'TEA-001'})['drafts']
        self.assertEqual([r['snapshot']['title'] for r in result], ['改版','第一版'])
        with self.assertRaises(ValueError):
            self.call('/drafts', {'sku':'OAT-001','title':'不可引用','source_id':source['id']})

    def test_catalog_edit_preserves_snapshots_and_rejects_stale_revision(self):
        sku = 'TEA-001'
        before = self.call('/detail', query={'sku':sku})
        self.assertEqual(before['product']['revision'], 0)
        self.assertEqual(before['changes'], [])
        self.call('/drafts', {'sku':sku, 'title':'初稿'})
        payload = {'sku':sku, 'expected_revision':0, 'name':'新茶', 'brand':'甲品牌', '_actor':'甲'}
        result = self.call('/edit',payload)
        self.assertEqual(result,{'sku':sku,'revision':1})
        self.assertEqual(self.call('/edit',payload),result)
        for attempted in (dict(payload,name='并发旧值'), dict(payload,_actor='乙')):
            with self.assertRaises(products.EditConflict):
                self.call('/edit',attempted)
        with self.assertRaises(ValueError):
            self.call('/edit',dict(payload,expected_revision=1,stock=99))
        self.call('/drafts', {'sku':sku, 'title':'新版'})
        detail = self.call('/detail', query={'sku':sku})
        self.assertEqual([(d['snapshot']['product'],d['snapshot']['brand']) for d in detail['drafts']],
                         [('新茶','甲品牌'),(before['product']['name'],'')])
        self.assertEqual(len(detail['changes']),1)
        change = detail['changes'][0]
        self.assertEqual((change['actor'],change['old_name'],change['new_name'],change['old_brand'],change['new_brand']),
                         ('甲',before['product']['name'],'新茶','','甲品牌'))
        self.assertEqual(self.call('/list',query={'q':'甲品牌'})['rows'][0]['sku'],sku)
        self.assertEqual(self.call('/edit',dict(payload,brand='',expected_revision=1))['revision'],2)

    def test_preserve_pptx_extract_text_and_picture(self):
        xml = '<a:p xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:r><a:t>茉莉茶</a:t></a:r></a:p>'
        original = deck(xml, image=True)
        source = self.call('/assets', {'sku':'TEA-001','filename':'品牌.pptx','base64':base64.b64encode(original).decode()})
        self.assertEqual(source['imported_images'], 1)
        download = self.call('/asset', query={'id':source['id']})
        self.assertEqual(base64.b64decode(download['base64']), original)
        rows = self.call('/detail', query={'sku':'TEA-001'})['sources']
        ppt = next(row for row in rows if row['kind']=='pptx')
        self.assertIn('茉莉茶',ppt['content'])
        picture = next(row for row in rows if row['kind']=='image')
        draft = self.call('/drafts',{'sku':'TEA-001','image_id':picture['id'],'title':'冷萃'})
        self.assertEqual(draft['snapshot']['image_id'],picture['id'])

    def test_presentation_slide_order_and_hidden_slides(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out,'w') as file:
            file.writestr('[Content_Types].xml','<Types/>')
            file.writestr('ppt/presentation.xml', '<presentation xmlns:r="urn:relationships"><sldIdLst>'
                          '<sldId r:id="r2"/><sldId r:id="r3"/><sldId r:id="r1"/></sldIdLst></presentation>')
            file.writestr('ppt/_rels/presentation.xml.rels','<Relationships>'+''.join(
                '<Relationship Id="r%d" Type="urn:office/slide" Target="slides/slide%d.xml"/>' % (i,i)
                for i in (1,2,3))+'</Relationships>')
            for i in (1,2,3):
                file.writestr('ppt/slides/slide%d.xml' % i,
                              '<sld show="%d" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                              '<a:p><a:t>文字%d</a:t></a:p></sld>' % (i!=3,i))
        self.assertEqual(products.slides_text(out.getvalue()),'第 1 页\n文字2\n\n第 3 页\n文字1')

    def test_source_url_and_invalid_files(self):
        with self.assertRaises(ValueError):
            self.call('/links', {'sku':'TEA-001','title':'链接','url':'javascript:alert(1)'})
        with self.assertRaises(ValueError):
            self.call('/assets', {'sku':'TEA-001','filename':'X.pptx','base64':'!!!!'})
        for xml in ['<!DOCTYPE a><a/>', '<!DOCTYPE a><a/>'.encode('utf-16')]:
            with self.assertRaises(ValueError):
                products.slides_text(deck(xml))
        self.assertEqual(products.source_url('https://example.com/x'), 'https://example.com/x')

    def test_group_price_and_mechanism_are_snapshotted(self):
        trade.init(self.db)
        trade.create_group(self.db, dict(code='GRP', name='活动', client='客户', brand='品牌',
            mechanism='包邮', starts_on='2026-12-01', ends_on='2026-12-02', items=[
            dict(sku='TEA-001', name='茶', warehouse='仓', kind='代发', retail_cents=2500,
                 supply_cents=2000, cost_cents=1500)]))
        draft=self.call('/drafts', {'sku':'TEA-001','title':'商品','group_code':'GRP','retail_cents':1})
        self.db.execute("UPDATE tr_items SET retail_cents=9999 WHERE group_code='GRP'")
        with self.assertRaises(ValueError):
            self.call('/drafts', {'sku':'OAT-001','title':'商品','group_code':'GRP'})
        ref=self.call('/detail', query={'sku':'TEA-001'})['drafts'][0]['snapshot']
        self.assertEqual(ref['retail_cents'],2500)
        self.assertEqual(draft['snapshot']['mechanism'],'包邮')
