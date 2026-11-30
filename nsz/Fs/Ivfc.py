from nsz.Fs.File import File

MEDIA_SIZE = 0x200


class IvfcLevel:
    def __init__(self, offset, size, blockSize, reserved):
        self.offset = offset
        self.size = size
        self.blockSize = blockSize
        self.reserved = reserved


class Ivfc(File):
    def __init__(
        self, path=None, mode=None, cryptoType=-1, cryptoKey=-1, cryptoCounter=-1
    ):
        self.magic = None
        self.magicNumber = None
        self.masterHashSize = None
        self.numberLevels = None
        self.levels = []
        self.hash = None
        super().__init__(path, mode, cryptoType, cryptoKey, cryptoCounter)

    def open(
        self,
        file=None,
        mode="rb",
        cryptoType=-1,
        cryptoKey=-1,
        cryptoCounter=-1,
        meta_only=False,
    ):
        super().open(
            file, mode, cryptoType, cryptoKey, cryptoCounter, meta_only
        )
        self.rewind()
        self.magic = self.read(0x4)
        self.magicNumber = self.readInt32()
        self.masterHashSize = self.readInt32()
        self.numberLevels = self.readInt32()

        for i in range(self.numberLevels - 1):
            self.levels.append(
                IvfcLevel(
                    self.readInt64(),
                    self.readInt64(),
                    self.readInt32(),
                    self.readInt32(),
                )
            )

        self.read(32)
        self.hash = self.read(32)
