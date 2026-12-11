"""Read current slide text from a bounded, unencrypted PowerPoint 97–2003 file.

Read only the top-level CFB streams and walked records. Ignore macros, links,
embedded objects, notes, deleted slides and prior text revisions.
"""
import struct


END = 0xfffffffe
FREE = 0xffffffff
MAX_TEXT = 24000


def require(condition):
    if not condition:
        raise ValueError('旧版 PPT 结构不受支持或文件不完整，请用 PowerPoint 另存为 PPTX 后上传')


def word(data, at):
    return int.from_bytes(data[at:at + 4], 'little')


class Compound:
    def __init__(self, data):
        require(512 <= len(data) <= 16 * 1024 * 1024 and data[:8] == bytes.fromhex('d0cf11e0a1b11ae1'))
        version, endian, shift, mini_shift = struct.unpack_from('<4H', data, 26)
        require(endian == 0xfffe and (version, shift) in ((3, 9), (4, 12)) and mini_shift == 6)
        self.size = 1 << shift
        self.data = memoryview(data)
        self.count = len(data) // self.size - 1
        require(len(data) % self.size == 0 and word(data,56) == 4096)
        difat = list(struct.unpack_from('<109I', data, 76))
        indirect, count = word(data, 68), word(data, 72)
        used = set()
        # A normal CFB needs at most one FAT entry per addressable sector.
        max_fat = (self.count + self.size//4 - 1) // (self.size//4)
        require(word(data,44) <= max_fat and count <= (max_fat+self.size//4-2)//(self.size//4-1))
        for _ in range(count):
            require(indirect not in used)
            used.add(indirect)
            entries = struct.unpack('<%dI' % (self.size//4), self.sector(indirect))
            difat.extend(entries[:-1])
            indirect = entries[-1]
        fat_ids = [index for index in difat if index != FREE]
        require(len(fat_ids) == word(data, 44) and len(fat_ids) <= self.count and len(set(fat_ids)) == len(fat_ids))
        self.fat = []
        for index in fat_ids:
            self.fat.extend(struct.unpack('<%dI' % (self.size//4), self.sector(index)))
        require(len(self.fat) >= self.count)
        directory = self.normal_stream(word(data,48))
        require(len(directory) >= 128 and len(directory) <= 4 * 1024 * 1024)
        self.entries = [directory[n:n+128] for n in range(0,len(directory),128)]
        root = self.entries[0]
        require(root[66] == 5)
        self.mini_stream = self.normal_stream(word(root,116), word(root,120))
        mini_size = word(data,64) * self.size
        mini_bytes = self.normal_stream(word(data,60), mini_size)
        self.minifat = struct.unpack('<%dI' % (len(mini_bytes)//4), mini_bytes)
        self.names = {}
        pending = [word(root,76)]
        seen = set()
        while pending:
            n = pending.pop()
            if n == FREE:
                continue
            require(n < len(self.entries) and n not in seen)
            seen.add(n)
            entry = self.entries[n]
            length = int.from_bytes(entry[64:66], 'little')
            require(2 <= length <= 64 and length % 2 == 0)
            name = entry[:length-2].decode('utf-16le')
            if entry[66] == 2 and name in ('PowerPoint Document','Current User'):
                require(name not in self.names)
                self.names[name] = entry
            pending.extend((word(entry,68),word(entry,72)))

    def sector(self, n):
        require(n < self.count)
        return self.data[(n+1)*self.size:(n+2)*self.size]

    @staticmethod
    def chain(first, table, limit, length):
        seen = set()
        while first != END:
            require(first < min(limit,len(table)) and first not in seen and len(seen) < length)
            seen.add(first)
            yield first
            first = table[first]

    def normal_stream(self, first, size=None):
        if size == 0:
            return b''
        require(size is None or size <= len(self.data))
        length = self.count if size is None else (size+self.size-1)//self.size
        block = b''.join(self.sector(i) for i in self.chain(first,self.fat,self.count,length))
        require(size is None or len(block) >= size)
        return block[:size]

    def read(self, name):
        require(name in self.names)
        entry = self.names[name]
        first, size = word(entry,116), int.from_bytes(entry[120:128], 'little')
        if size >= 4096:
            return self.normal_stream(first,size)
        length = (size+63)//64
        pieces = [self.mini_stream[i*64:(i+1)*64]
                  for i in self.chain(first,self.minifat,len(self.mini_stream)//64,length)]
        result = b''.join(pieces)
        require(len(result) >= size)
        return result[:size]


def slides_text(data):
    compound = Compound(data)
    doc = compound.read('PowerPoint Document')
    user = compound.read('Current User')
    require(len(user) >= 20 and struct.unpack_from('<H',user,2)[0] == 4086)
    if word(user,12) != 0xe391c05f:
        raise ValueError('请先解密品牌 PPT，或另存为未加密的 PPTX')
    edit = word(user,16)
    budget = 160000

    def record(at, end):
        nonlocal budget
        budget -= 1
        require(budget >= 0 and 0 <= at <= end-8 <= len(doc)-8)
        tag, kind, length = struct.unpack_from('<HHI',doc,at)
        require(length <= end-at-8)
        return tag, kind, at+8, at+8+length

    def records(start, end):
        while start < end:
            tag, kind, a, b = record(start,end)
            yield tag,kind,a,b
            start = b

    pointers = {}
    seen = set()
    root_id = None
    mapping_count = 0
    while True:
        require(edit not in seen and len(seen) < 2048)
        seen.add(edit)
        _, kind, a, b = record(edit,len(doc))
        require(kind == 4085 and b-a >= 28)
        previous, directory, document_id = struct.unpack_from('<III',doc,a+8)
        if root_id is None:
            root_id = document_id
        _, kind, i, end = record(directory,len(doc))
        require(kind in (6001,6002))
        while i < end:
            require(end-i >= 4)
            header = word(doc,i)
            count, first = header >> 20, header & 0xfffff
            i += 4
            require(0 < count <= (end-i)//4 and 0 < first < 0xfffff)
            mapping_count += count
            require(mapping_count <= 200000)
            for n in range(count):
                pointers.setdefault(first+n,word(doc,i+4*n))
            require(len(pointers) <= 100000)
            i += 4*count
        if previous == 0:
            break
        edit = previous
    require(root_id in pointers)
    _, kind, start, end = record(pointers[root_id],len(doc))
    require(kind == 1000)

    def decode_atom(kind, a, b):
        encoding = 'utf-16le' if kind == 4000 else 'latin-1'
        return doc[a:min(b,a+2*MAX_TEXT)].decode(encoding,errors='replace').replace('\r','\n').replace('\x0b','\n').strip()

    def shape_text(start,end,depth=0):
        require(depth <= 40)
        for tag,kind,a,b in records(start,end):
            if kind in (4000,4008):
                yield decode_atom(kind,a,b)
            elif tag & 15 == 15 or kind == 0xf00d:
                yield from shape_text(a,b,depth+1)

    slides=[]
    for tag,kind,a,b in records(start,end):
        if kind == 4080 and tag >> 4 == 0:
            for _,kind,i,j in records(a,b):
                if kind == 1011:
                    require(j-i >= 4 and len(slides) < 250)
                    slides.append((word(doc,i),[]))
                elif slides and kind in (4000,4008):
                    slides[-1][1].append(decode_atom(kind,i,j))
    require(slides)
    out=[]
    length=0
    for number,(ref,notes) in enumerate(slides,1):
        require(ref in pointers)
        _,kind,a,b=record(pointers[ref],len(doc))
        require(kind == 1006)
        seen_text=set()
        for source in (notes,shape_text(a,b)):
            for candidate in source:
                if candidate and candidate not in seen_text:
                    if not seen_text:
                        out.append('第 %d 页' % number)
                    seen_text.add(candidate)
                    out.append(candidate)
                    length+=len(candidate)+1
                    if length>=MAX_TEXT:
                        return '\n'.join(out)[:MAX_TEXT]
        if seen_text:
            out.append('')
    return '\n'.join(out).strip()[:MAX_TEXT]
