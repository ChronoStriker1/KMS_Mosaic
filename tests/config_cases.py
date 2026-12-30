import random


TEXTS = ("htop", "tail -F /var/log/syslog", "/mnt/user/a b.mp4", "audio=no", "1.0")
ALPHABET = ("a", "b", " ", "'", '"', "#", "\\", "\n", "\t", "é", "-", "$", "=")
TEXT_OPTIONS = (
    "--connector", "--font", "--panscan", "--playlist", "--playlist-extended", "--playlist-fifo", "--mpv-out",
    "--mpv-opt", "--video", "--video-opt", "--pane-a", "--pane-b", "--pane-c", "--pane-d",
)
NUMBER_OPTIONS = (
    "--font-size", "--right-frac", "--video-frac", "--pane-split", "--fs-cycle-sec", "--show-osd", "--osd-pane",
    "--fullscreen-pane", "--fullscreen-cycle", "--transition-ms", "--video-rotate",
)
FLAGS = (
    "--no-video", "--no-panes", "--smooth", "--loop-file", "--loop", "--loop-playlist", "--shuffle", "--no-osd",
    "--atomic", "--atomic-nonblock", "--gl-finish",
)
PANE_TEXT_OPTIONS = (
    "--pane", "--pane-playlist", "--pane-playlist-extended", "--pane-playlist-fifo", "--pane-video",
    "--pane-mpv-opt", "--pane-mpv-out", "--pane-panscan", "--pane-sync-group",
)
PANE_NUMBER_OPTIONS = ("--pane-video-rotate", "--pane-watchdog")
CHOICES = {
    "--mode": ("1920x1080@60", "3840x2160", "1920x1080@0"),
    "--rotate": ("0", "90", "180", "270"),
    "--layout": ("stack", "row", "2x1", "1x2", "2over1", "1over2", "overlay"),
    "--visibility-mode": ("neither", "no-video", "no-terminal"),
    "--pane-count": ("1", "2", "3", "4", "5"),
    "--roles": ("AB", "BA", "BCA", "CDBA", "ABC"),
    "--split-tree": ("row:50(0,1)", "row:50(0,col:50(1,2))", "col:60(0,row:50(1,col:50(2,3)))"),
}


def random_text(rng: random.Random) -> str:
    if rng.random() < 0.5:
        return rng.choice(TEXTS)
    return "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 8)))


def random_option(rng: random.Random) -> tuple[str, ...]:
    number = str(rng.choice((0, 1, 2, 3, 4, 5, 30, 90, 100)))
    pane = str(rng.randint(1, 5))
    name = rng.choice(tuple(CHOICES))
    return rng.choice((
        (rng.choice(TEXT_OPTIONS), random_text(rng)),
        (rng.choice(NUMBER_OPTIONS), number),
        (rng.choice(FLAGS),),
        (rng.choice(PANE_TEXT_OPTIONS), pane, random_text(rng)),
        (rng.choice(PANE_NUMBER_OPTIONS), pane, number),
        ("--pane-media", pane),
        (name, rng.choice(CHOICES[name])),
    ))


def random_configs(seed: int, count: int) -> list[list[tuple[str, ...]]]:
    rng = random.Random(seed)
    return [[random_option(rng) for _ in range(rng.randint(1, 7))] for _ in range(count)]


def smallest_failure(config, fails):
    index = 0
    while index < len(config):
        shorter = config[:index] + config[index + 1:]
        if shorter and fails(shorter):
            config, index = shorter, 0
        else:
            index += 1
    return config
