import base64
import sqlite3
import struct
import unittest
import zlib

import product_ppt
import products
from test_products import PNG
from test_products_legacy import binary_deck


def record(kind, data, tag=0):
    return struct.pack("<HHI",tag,kind,len(data))+data


def deck(blobs, *, visible=True, bad_offset=False, second_uid=False):
    # Extend the legacy test fixture with a live slide, Escher store and Pictures stream.
    file = bytearray(binary_deck())
    for sector in range(18,26):
        struct.pack_into("<I",file,512+4*sector,sector+1 if sector<25 else product_ppt.END)
    struct.pack_into("<I",file,1024+2*128+72,3)
    name = "Pictures\0".encode("utf-16le")
    file[1408:1408+len(name)] = name
    struct.pack_into("<HBBIII",file,1408+64,len(name),2,1,*([product_ppt.FREE]*3))
    struct.pack_into("<IQ",file,1408+116,18,4096)
    pictures = b""
    store = b""
    props = b""
    for i, media in enumerate(blobs,1):
        uid = bytes([i])*16
        content = uid + (uid if second_uid else b"") + b"\xff" + media
        image = record(0xf01e,content,(0x6e0+int(second_uid))<<4)
        offset = len(pictures) if not bad_offset else 0xffffffff
        fbse = bytes([6,6])+uid+bytes(2)+struct.pack("<III",len(image),1,offset)+bytes(4)
        store += record(0xf007,fbse,0x62)
        pictures += image
        if visible:
            props += record(0xf00b,struct.pack("<HI",0x4104,i),0x13)
    assert len(pictures)<=4096
    group = record(1035,record(0xf000,record(0xf001,store,len(blobs)<<4|15),15),15)
    refs = record(1011,struct.pack("<5I",2,0,0,256,0))+record(4000,"商品".encode("utf-16le"))
    doc = record(1000,group+record(4080,refs,15),15)
    slide = record(1006,record(1036,record(0xf002,props,15),15),15)
    persist = len(doc)+len(slide)
    pointers = record(6002,struct.pack("<III",2<<20|1,0,len(doc)))
    edit_at = persist+len(pointers)
    edit = record(4085,struct.pack("<7I",256,0,0,persist,1,3,0))
    file[1536:5632] = (doc+slide+pointers+edit).ljust(4096,b"\0")
    struct.pack_into("<I",file,5632+16,edit_at)
    return bytes(file)+pictures.ljust(4096,b"\0")


class PptPicturesTests(unittest.TestCase):
    def assets(self, data):
        images = []
        self.assertIn("商品",product_ppt.slides_text(data,validate_image=products.image_type,images=images))
        return images

    def test_original_and_asset_saved(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        products.init(db)
        products.seed(db)
        data = deck([PNG,PNG],second_uid=True)
        result = products.upload(db,{"filename":"样例.ppt","base64":base64.b64encode(data).decode()},"SKN-001")
        self.assertEqual(result["imported_images"],1)
        for kind, expected in (("ppt",data),("image",PNG)):
            row = db.execute("SELECT blob FROM product_sources WHERE sku=? AND kind=?",("SKN-001",kind)).fetchone()
            self.assertEqual(row[0],expected)

    def test_ignore_unused_malformed_and_unverified_images(self):
        for data in (deck([PNG],visible=False),deck([PNG],bad_offset=True),
                     deck([PNG[:-1]]),deck([PNG[:20]+b"bad!"+PNG[24:]])):
            self.assertEqual(self.assets(data),[])

    def test_limit_assets(self):
        blobs = []
        for i in range(10):
            text = b"tEXtlabel\0"+str(i).encode()
            extra = struct.pack(">I",len(text)-4)+text+struct.pack(">I",zlib.crc32(text))
            blobs.append(PNG[:-12]+extra+PNG[-12:])
        self.assertEqual(len(self.assets(deck(blobs))),8)
