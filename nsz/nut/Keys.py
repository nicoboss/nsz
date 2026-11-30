import os
import sys
import re
from traceback import format_exc
from nsz.nut import aes128
from binascii import crc32, unhexlify as uhx
from nsz.nut import Print
from pathlib import Path
import hashlib

# from multiprocessing import *
from multiprocessing.process import current_process

keys = {}
titleKeks = []
keyAreaKeys = []
loadedKeysFile = "non-existing prod.keys/keys.txt"
keys_loaded = None
loaded_keys_revisions = []
incorrect_keys_revisions = []
loaded_keys_checksum = None


class MissingKeyError(IOError):
    pass


# This are NOT the keys but only a 4 bytes long checksum!
# See https://en.wikipedia.org/wiki/Cyclic_redundancy_check
# An infinite amount of inputs leads to the same CRC32 checksum
# crc32(aes_key_generation_source) = 459881589 but
# crc32(TopSecretsEtM) = 459881589 too => No keys were shared!
# Use https://github.com/bediger4000/crc32-file-collision-generator
# to generate your own CRC32 collisions if you don't believe my proof.
crc32_checksum = {
    "aes_kek_generation_source": 2545229389,
    "aes_key_generation_source": 459881589,
    "titlekek_source": 3510501772,
    "key_area_key_application_source": 4130296074,
    "key_area_key_ocean_source": 3975316347,
    "key_area_key_system_source": 4024798875,
    "master_key_00": 3540309694,
    "master_key_01": 3477638116,
    "master_key_02": 2087460235,
    "master_key_03": 4095912905,
    "master_key_04": 3833085536,
    "master_key_05": 2078263136,
    "master_key_06": 2812171174,
    "master_key_07": 1146095808,
    "master_key_08": 1605958034,
    "master_key_09": 3456782962,
    "master_key_0a": 2012895168,
    "master_key_0b": 3813624150,
    "master_key_0c": 3881579466,
    "master_key_0d": 723654444,
    "master_key_0e": 2690905064,
    "master_key_0f": 4082108335,
    "master_key_10": 788455323,
    "master_key_11": 1214507020,
    "master_key_12": 1051942134,
    "master_key_13": 2476807835,
    "master_key_14": 2448653557,
    "master_key_15": 4071812001,
}


def getMasterKeyIndex(i):
    if i > 0:
        return i - 1
    else:
        return 0


def keyAreaKey(cryptoType, i):
    return keyAreaKeys[cryptoType][i]


def get(key):
    return keys[key]


def getTitleKek(i):
    return titleKeks[i]


def decryptTitleKey(key, i):
    kek = getTitleKek(i)

    crypto = aes128.AESECB(uhx(kek))
    return crypto.decrypt(key)


def encryptTitleKey(key, i):
    kek = getTitleKek(i)

    crypto = aes128.AESECB(uhx(kek))
    return crypto.encrypt(key)


def changeTitleKeyMasterKey(key, currentMasterKeyIndex, newMasterKeyIndex):
    return encryptTitleKey(
        decryptTitleKey(key, currentMasterKeyIndex), newMasterKeyIndex
    )


def generateKek(src, masterKey, kek_seed, key_seed):
    kek = []
    src_kek = []

    crypto = aes128.AESECB(masterKey)
    kek = crypto.decrypt(kek_seed)

    crypto = aes128.AESECB(kek)
    src_kek = crypto.decrypt(src)

    if key_seed is not None:
        crypto = aes128.AESECB(src_kek)
        return crypto.decrypt(key_seed)
    else:
        return src_kek


def unwrapAesWrappedTitlekey(wrappedKey, keyGeneration):
    aes_kek_generation_source = getKey("aes_kek_generation_source")
    aes_key_generation_source = getKey("aes_key_generation_source")

    kek = generateKek(
        getKey("key_area_key_application_source"),
        getMasterKey(keyGeneration),
        aes_kek_generation_source,
        aes_key_generation_source,
    )

    crypto = aes128.AESECB(kek)
    return crypto.decrypt(wrappedKey)


def getKey(key):
    if key not in keys:
        errorMsg = "{} missing from {}! This will lead to corrupted output.".format(
            key, loadedKeysFile
        )
        Print.error(700, errorMsg)
        raise MissingKeyError(errorMsg)
    foundKey = uhx(keys[key])
    foundKeyChecksum = crc32(foundKey)
    if key in crc32_checksum:
        if crc32_checksum[key] != foundKeyChecksum:
            Print.error(
                701,
                "{} from {} is invalid (crc32 mismatch)! This will lead to corrupted output.".format(
                    key, loadedKeysFile
                ),
            )
            raise OSError(
                "{} from {} is invalid (crc32 mismatch)! This will lead to corrupted output.".format(
                    key, loadedKeysFile
                )
            )
    elif current_process().name == "MainProcess":
        Print.info(f"Unconfirmed: crc32({key}) = {foundKeyChecksum}")
    return foundKey


def getMasterKey(masterKeyIndex):
    return getKey(f"master_key_{masterKeyIndex:02x}")


def existsMasterKey(masterKeyIndex):
    return f"master_key_{masterKeyIndex:02x}" in keys


def getExistingMasterKeys():
    return [k for k in crc32_checksum if k.startswith("master_key")]


def getMissingMasterKeys():
    existing_keys = getExistingMasterKeys()
    return [
        k
        for k in existing_keys
        if k not in loaded_keys_revisions and k not in incorrect_keys_revisions
    ]


def load(fileName):
    try:
        global keyAreaKeys
        global titleKeks
        global loadedKeysFile
        global keys_loaded
        global loaded_keys_revisions
        global incorrect_keys_revisions
        global loaded_keys_checksum
        loadedKeysFile = fileName
        loaded_keys_revisions = []
        incorrect_keys_revisions = []

        with open(fileName, encoding="utf8") as f:
            for line in f.readlines():
                r = re.match(r"\s*([a-z0-9_]+)\s*=\s*([A-F0-9]+)\s*", line, re.I)
                if r:
                    keys[r.group(1)] = r.group(2)

        aes_kek_generation_source = getKey("aes_kek_generation_source")
        aes_key_generation_source = getKey("aes_key_generation_source")
        titlekek_source = getKey("titlekek_source")
        key_area_key_application_source = getKey("key_area_key_application_source")
        key_area_key_ocean_source = getKey("key_area_key_ocean_source")
        key_area_key_system_source = getKey("key_area_key_system_source")

        keyAreaKeys = []
        for i in range(32):
            keyAreaKeys.append([None, None, None])

        for i in range(32):
            if not existsMasterKey(i):
                continue
            try:
                masterKey = getMasterKey(i)
                crypto = aes128.AESECB(masterKey)
                titleKeks.append(crypto.decrypt(titlekek_source).hex())
                keyAreaKeys[i][0] = generateKek(
                    key_area_key_application_source,
                    masterKey,
                    aes_kek_generation_source,
                    aes_key_generation_source,
                )
                keyAreaKeys[i][1] = generateKek(
                    key_area_key_ocean_source,
                    masterKey,
                    aes_kek_generation_source,
                    aes_key_generation_source,
                )
                keyAreaKeys[i][2] = generateKek(
                    key_area_key_system_source,
                    masterKey,
                    aes_kek_generation_source,
                    aes_key_generation_source,
                )
                loaded_keys_revisions.append(f"master_key_{i:02x}")
            except MissingKeyError as e:
                # Print is handled in getKey
                incorrect_keys_revisions.append(f"master_key_{i:02x}")
            except Exception as e:
                Print.error(703, str(e))
                incorrect_keys_revisions.append(f"master_key_{i:02x}")

        if incorrect_keys_revisions:
            keys_loaded = False
        else:
            keys_loaded = True

        with open(fileName, "rb") as f:
            loaded_keys_checksum = hashlib.sha256(f.read()).hexdigest()
        return keys_loaded

    except BaseException as e:
        Print.error(702, format_exc())

        keys_loaded = False
        return keys_loaded


def getLoadedKeysChecksum():
    return loaded_keys_checksum


def getLoadedKeysRevisions():
    return loaded_keys_revisions


def getIncorrectKeysRevisions():
    return incorrect_keys_revisions


def load_default(customKeysPath=None):
    keyfiles = []
    custom_keyfiles = []
    if customKeysPath:
        customPath = Path(customKeysPath).expanduser()
        if customPath.is_dir():
            custom_keyfiles = [
                customPath.joinpath("prod.keys"),
                customPath.joinpath("keys.txt"),
            ]
        else:
            custom_keyfiles = [customPath]
        keyfiles.extend(custom_keyfiles)

    keyScriptPath = Path(sys.argv[0]).resolve().parent
    keyfiles.extend(
        [
            keyScriptPath / "prod.keys",
            keyScriptPath / "keys.txt",
        ]
    )

    for d in config_dirs():
        keyfiles.extend(
            [
                d / "prod.keys",
                d / "keys.txt",
            ]
        )

    keys_loaded = False

    for kf in keyfiles:
        if kf.is_file():
            keys_loaded = load(str(kf))
            if keys_loaded:
                break

    if not keys_loaded:
        if customKeysPath:
            errorMsg = "Failed to load keys file(s) from --keys:\n"
            errorMsg += "\n".join(str(kf) for kf in custom_keyfiles)
        else:
            errorMsg = "Failed to load default keys files:\n"
            for i, kf in enumerate(keyfiles):
                if i:
                    errorMsg += "\nor "
                errorMsg += str(kf)

            errorMsg += (
                "\n\nPlease dump your keys using "
                "https://gbatemp.net/download/lockpick_rcm-1-9-15-fw-20-zoria.39129/\n"
            )
        Print.error(703, errorMsg)

    return keys_loaded


def config_dirs():
    dirs = [
        # legacy location first
        Path.home() / ".switch",
    ]

    # XDG Base Directory spec
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        dirs.append(Path(xdg) / "nsz")
    else:
        dirs.append(Path.home() / ".config" / "nsz")

    return dirs
