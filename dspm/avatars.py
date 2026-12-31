"""桌面端与服务端共用头像编号。旧版 1～3 的含义保持不变。"""

PRESETS = {
    "default:4": "伊卡洛斯",
    "default:5": "史蒂夫机甲",
    "default:6": "花瓶机甲",
    "default:7": "鲸鱼娘机甲",
    "default:8": "龙娘机甲",
}

DEFAULT_CODES = frozenset(("default:1", "default:2", "default:3", *PRESETS))
