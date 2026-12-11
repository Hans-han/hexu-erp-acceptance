import base64
import sqlite3
import struct
import unittest

import products
import product_ppt


def binary_deck():
    # Two top-level streams and a compact edit history. All data stays in memory.
    def record(kind, payload, tag=0):
        return struct.pack('<HHI', tag,kind,len(payload)) + payload
    text='山茶护手霜'.encode('utf-16le')
    refs=record(1011,struct.pack('<5I',2,0,0,256,0)) + record(4000,text)
    doc=record(1000,record(4080,refs,15),15)
    slide_at=len(doc)
    slide=record(1006,record(0xf00d,record(4000,'规格 25 g'.encode('utf-16le'))),15)
    persist_at=slide_at+len(slide)
    pointers=record(6002,struct.pack('<III',2<<20|1,0,slide_at))
    edit_at=persist_at+len(pointers)
    edit=record(4085,struct.pack('<7I',256,0,0,persist_at,1,3,0))
    current=record(4086,struct.pack('<III',20,0xe391c05f,edit_at)+bytes(16))
    head=bytearray(512)
    head[:8]=bytes.fromhex('d0cf11e0a1b11ae1')
    struct.pack_into('<HHHHH',head,24,62,3,65534,9,6)
    struct.pack_into('<9I',head,40,0,1,1,0,4096,product_ppt.END,0,product_ppt.END,0)
    struct.pack_into('<109I',head,76,0,*([product_ppt.FREE]*108))
    fat=[product_ppt.FREE]*128
    fat[0]=0xfffffffd
    fat[1]=product_ppt.END
    for first in (2,10):
        for idx in range(first,first+7):
            fat[idx]=idx+1
        fat[first+7]=product_ppt.END
    def entry(name, kind, first, size, right=product_ppt.FREE, child=product_ppt.FREE):
        buf=bytearray(128)
        raw=(name+'\0').encode('utf-16le')
        buf[:len(raw)]=raw
        struct.pack_into('<HBBIII',buf,64,len(raw),kind,1,product_ppt.FREE,right,child)
        struct.pack_into('<IQ',buf,116,first,size)
        return buf
    directory=entry('Root Entry',5,product_ppt.END,0,child=1)
    directory.extend(entry('PowerPoint Document',2,2,4096,right=2))
    directory.extend(entry('Current User',2,10,4096))
    return (bytes(head)+struct.pack('<128I',*fat)+directory.ljust(512,b'\0')
            +(doc+slide+pointers+edit).ljust(4096,b'\0')+current.ljust(4096,b'\0'))


class LegacyMaterialTests(unittest.TestCase):
    def test_current_binary_slides_and_original_file(self):
        original=binary_deck()
        self.assertEqual(product_ppt.slides_text(original),'第 1 页\n山茶护手霜\n规格 25 g')
        with self.assertRaises(ValueError):
            product_ppt.slides_text(original[:1023])
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        products.init(db)
        products.seed(db)
        ref=products.upload(db,{'filename':'品牌.ppt','base64':base64.b64encode(original).decode()},'SKN-001')
        saved=products.api(db,'GET','/asset',{},ref)
        self.assertEqual(saved['filename'],'品牌.ppt')
        self.assertEqual(base64.b64decode(saved['base64']),original)
