from nsz.Fs.File import BaseFile
from nsz.Fs.Ticket import Ticket
from hashlib import sha256
from struct import Struct, unpack
from nsz import Fs
import os
from pathlib import Path
from nsz.nut import Print
from nsz.Fs.BaseFs import BaseFs
from nsz.nut import Titles

MEDIA_SIZE = 0x200


class Pfs0Stream(BaseFile):
    def __init__(self, headerSize, stringTableSize, path, mode="wb"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        super().__init__(path, mode)
        self.headerSize = headerSize
        self._stringTableSize = stringTableSize
        self.files = []
        self.actualSize = 0
        self.f.seek(self.headerSize)
        self.addpos = self.headerSize
        self.written = False

    def __enter__(self):
        return self

    def __exit__(self, type, value, traceback):
        self.close()

    def write(self, value, size=None):
        super().write(value, len(value))
        self.written = True
        pos = self.tell()
        if pos > self.actualSize:
            self.actualSize = pos

    def add(self, name, size, pleaseNoPrint=None):
        if self.written:
            self.addpos = self.tell()
            self.written = False
        Print.info(
            f"{name} {hex(size)} bytes to PFS0 at {hex(self.addpos)}",
            "ADDING",
            pleaseNoPrint=pleaseNoPrint,
        )
        partition = self.partition(self.addpos, size, n=BaseFile())
        self.files.append(
            {"name": name, "size": size, "offset": self.addpos, "partition": partition}
        )
        self.addpos += size
        return partition

    def get(self, name):
        for i in self.files:
            if i["name"] == name:
                return i["partition"]
        return None

    def resize(self, name, size):
        for i in self.files:
            if i["name"] == name:
                i["size"] = size
                return True
        return False

    def close(self):
        if self.isOpen():
            self.seek(0)
            self.write(self.getHeader())
            super().close()

    # 0xff => 0x1, 0x100 => 0x20, 0x1ff => 0x1, 0x120 => 0x20
    def align0x20(self, n):
        return 0x20 - n % 0x20

    def getStringTableSize(self):
        stringTableNonPadded = "\x00".join(file["name"] for file in self.files) + "\x00"
        headerSizeNonPadded = 0x10 + len(self.files) * 0x18 + len(stringTableNonPadded)
        stringTableSizePadded = len(stringTableNonPadded) + self.align0x20(
            headerSizeNonPadded
        )
        if self._stringTableSize is None:
            self._stringTableSize = stringTableSizePadded
        elif len(stringTableNonPadded) > self._stringTableSize:
            self._stringTableSize = len(stringTableNonPadded)
        return self._stringTableSize

    def updateHashHeader(self):
        pass

    def getFirstFileOffset(self):
        return self.files[0].offset

    def getHeader(self):
        stringTableNonPadded = "\x00".join(file["name"] for file in self.files) + "\x00"
        stringTableSizePadded = self.getStringTableSize()
        stringTable = stringTableNonPadded + (
            "\x00" * (stringTableSizePadded - len(stringTableNonPadded))
        )
        headerSize = 0x10 + len(self.files) * 0x18 + stringTableSizePadded

        h = b""
        h += b"PFS0"
        h += len(self.files).to_bytes(4, byteorder="little")
        h += (stringTableSizePadded).to_bytes(4, byteorder="little")
        h += b"\x00\x00\x00\x00"

        stringOffset = 0

        for f in self.files:
            h += (f["offset"] - headerSize).to_bytes(8, byteorder="little")
            h += f["size"].to_bytes(8, byteorder="little")
            h += stringOffset.to_bytes(4, byteorder="little")
            h += b"\x00\x00\x00\x00"

            stringOffset += len(f["name"]) + 1

        h += stringTable.encode()

        return h


class Pfs0VerifyStream:
    def __init__(self, headerSize, stringTableSize, mode="wb"):
        self.files = []
        self.binhash = sha256()
        self.pos = headerSize
        self.addpos = headerSize
        self._stringTableSize = stringTableSize

    def __enter__(self):
        return self

    def __exit__(self, type, value, traceback):
        pass

    def write(self, value, size=None):
        self.binhash.update(value)
        self.pos += len(value)

    def tell(self):
        return self.pos

    def add(self, name, size, pleaseNoPrint=None):
        Print.info(
            f"{name} {hex(size)} bytes to PFS0 at {hex(self.addpos)}",
            "ADDING",
            pleaseNoPrint=pleaseNoPrint,
        )
        self.files.append({"name": name, "size": size, "offset": self.addpos})
        self.addpos += size
        return self

    def get(self, name):
        return self

    def close(self):
        pass

    # 0xff => 0x1, 0x100 => 0x20, 0x1ff => 0x1, 0x120 => 0x20
    def align0x20(self, n):
        return 0x20 - n % 0x20

    def getStringTableSize(self):
        stringTableNonPadded = "\x00".join(file["name"] for file in self.files) + "\x00"
        headerSizeNonPadded = 0x10 + len(self.files) * 0x18 + len(stringTableNonPadded)
        stringTableSizePadded = len(stringTableNonPadded) + self.align0x20(
            headerSizeNonPadded
        )
        if self._stringTableSize is None:
            self._stringTableSize = stringTableSizePadded
        elif len(stringTableNonPadded) > self._stringTableSize:
            self._stringTableSize = len(stringTableNonPadded)
        return self._stringTableSize

    def getHash(self):
        hexHash = self.binhash.hexdigest()
        return hexHash

    def updateHashHeader(self):
        stringTableNonPadded = "\x00".join(file["name"] for file in self.files) + "\x00"
        stringTableSizePadded = self.getStringTableSize()
        stringTable = stringTableNonPadded + (
            "\x00" * (stringTableSizePadded - len(stringTableNonPadded))
        )
        headerSize = 0x10 + len(self.files) * 0x18 + stringTableSizePadded

        h = b""
        h += b"PFS0"
        h += len(self.files).to_bytes(4, byteorder="little")
        h += (stringTableSizePadded).to_bytes(4, byteorder="little")
        h += b"\x00\x00\x00\x00"

        stringOffset = 0
        for f in self.files:
            h += (f["offset"] - headerSize).to_bytes(8, byteorder="little")
            h += f["size"].to_bytes(8, byteorder="little")
            h += stringOffset.to_bytes(4, byteorder="little")
            h += b"\x00\x00\x00\x00"
            stringOffset += len(f["name"]) + 1

        if len(self.files) > 0:
            if self.files[0]["offset"] - headerSize > 0:
                stringTable += "\x00" * (self.files[0]["offset"] - headerSize)
        h += stringTable.encode()

        self.binhash.update(h)


class Pfs0(BaseFs):
    ENTRY_NAME_LENGTH_MAX = 0x300 # Bytes, excluding the terminating NUL
    _entryFormat = Struct("<QQI4x")

    def __init__(
        self,
        buffer,
        path=None,
        mode=None,
        cryptoType=-1,
        cryptoKey=-1,
        cryptoCounter=-1,
    ):
        super().__init__(
            buffer, path, mode, cryptoType, cryptoKey, cryptoCounter
        )

        if buffer:
            self.size = int.from_bytes(
                buffer[0x48:0x50], byteorder="little", signed=False
            )
            self.sectionStart = int.from_bytes(
                buffer[0x40:0x48], byteorder="little", signed=False
            )
            # self.offset += sectionStart
            # self.size -= sectionStart

    # 0xff => 0x1, 0x100 => 0x20, 0x1ff => 0x1, 0x120 => 0x20
    def align0x20(self, n):
        return 0x20 - n % 0x20

    def getPaddedHeaderSize(self):
        stringTableNonPadded = "\x00".join(file._path for file in self.files) + "\x00"
        headerSizeNonPadded = 0x10 + len(self.files) * 0x18 + len(stringTableNonPadded)
        return headerSizeNonPadded + self.align0x20(headerSizeNonPadded)

    def getHeaderSize(self):
        return self._headerSize

    def getStringTableSize(self):
        return self._stringTableSize

    def getFirstFileOffset(self):
        return self.files[0].offset

    def _readEntries(self):
        # Both formats store byte offsets into a separate UTF-8 name table
        if self.size < 0x10:
            raise OSError(f"Truncated {self.magic!r} header")
        fileCount, self._stringTableSize = unpack("<II", self.read(8))
        entrySize = self._entryFormat.size
        tableStart = 0x10 + entrySize * fileCount
        self._headerSize = tableStart + self._stringTableSize
        if self._headerSize > self.size:
            raise OSError(f"{self.magic!r} tables exceed partition size")

        for i in reversed(range(fileCount)):
            self.seek(0x10 + i * entrySize)
            entry = self._entryFormat.unpack(self.read(entrySize))
            offset, size, nameOffset = entry[:3]
            if offset + size > self.size - self._headerSize:
                raise OSError(f"{self.magic!r} entry {i} exceeds partition size")
            if nameOffset >= self._stringTableSize:
                raise OSError(f"Invalid name offset in {self.magic!r} entry {i}")

            self.seek(tableStart + nameOffset)
            remaining = self._stringTableSize - nameOffset
            readSize = min(remaining, self.ENTRY_NAME_LENGTH_MAX + 1)
            raw = self.read(readSize).partition(b"\0")[0]
            if len(raw) > self.ENTRY_NAME_LENGTH_MAX:
                raise OSError(f"Name too long in {self.magic!r} entry {i}")
            try:
                name = raw.decode("utf-8")
            except UnicodeDecodeError as error:
                raise OSError(f"Invalid UTF-8 in {self.magic!r} entry {i}") from error
            if not name:
                raise OSError(f"Empty name in {self.magic!r} entry {i}")
            yield offset, size, name, entry[3:]

    def open(
        self,
        path=None,
        mode="rb",
        cryptoType=-1,
        cryptoKey=-1,
        cryptoCounter=-1,
        meta_only=False,
    ):
        super().open(
            path, mode, cryptoType, cryptoKey, cryptoCounter, meta_only
        )
        self.rewind()
        # self.setupCrypto()
        # Print.info('cryptoType = ' + hex(self.cryptoType))
        # Print.info('titleKey = ' + (self.cryptoKey.hex()))
        # Print.info('cryptoCounter = ' + (self.cryptoCounter.hex()))

        self.magic = self.read(4)
        if self.magic != b"PFS0":
            raise OSError("Not a valid PFS0 partition " + str(self.magic))

        self.files = []
        for offset, size, name, _ in self._readEntries():
            Print.info(f"{name} {hex(size)} bytes at {hex(offset)}", "OPEN")

            if meta_only and "cnmt" not in name:
                continue

            f = Fs.factory(Path(name))

            f._path = name
            f.offset = offset
            f.size = size

            self.files.append(
                self.partition(offset + self._headerSize, f.size, f, autoOpen=False)
            )

        # load the title key of every ticket, a multi-content nsp has one per title
        tickets = []
        for file in self.files:
            if not isinstance(file, Ticket):
                continue
            try:
                file.open(None, None)
                if file.titleKey() != ("0" * 32):
                    Titles.get(file.titleId()).key = file.titleKey()
                tickets.append(file)
            except Exception:
                pass

        for file in self.files:
            if file not in tickets:
                try:
                    file.open(None, None)
                except Exception:
                    pass

        self.files.reverse()

    def getCnmt(self):
        return super().getCnmt()

    def printInfo(self, maxDepth=3, indent=0):
        tabs = "\t" * indent
        Print.info("\n%sPFS0\n" % (tabs))
        super().printInfo(maxDepth, indent)
