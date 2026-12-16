"""Solver visual local para desafios hCaptcha via CLIP zero-shot.

Sem servicos externos: classifica cada tile + objeto de referencia e aplica
regras deterministicas (tamanho vs referencia, eletricos, pets de casa).
"""

import io
import json

import open_clip
import torch
from PIL import Image

_MODEL = None
_PREPROCESS = None
_TOKENIZER = None
_LABELS = None
_TEXT_FEATS = None


# ---------------------------------------------------------------- bancos

TAMANHOS = {
    "bird": 18, "dog": 80, "cat": 55, "fish": 12, "rabbit": 40, "parrot": 40,
    "hamster": 15, "turtle": 30, "guinea pig": 25, "canary": 15, "horse": 220,
    "cow": 250, "sheep": 90, "pig": 100, "goat": 85, "chicken": 35, "rooster": 45,
    "duck": 40, "duckling": 15, "goose": 60, "swan": 90, "pigeon": 25,
    "sparrow": 12, "owl": 40, "eagle": 50, "frog": 10, "snake": 120,
    "butterfly": 8, "bee": 2, "snail": 5, "mouse": 8, "rat": 20, "squirrel": 25,
    "bear": 180, "wolf": 120, "fox": 70, "monkey": 60, "elephant": 350,
    "lion": 180, "tiger": 180, "giraffe": 500, "zebra": 220, "kangaroo": 160,
    "dolphin": 220, "whale": 1500, "shark": 300, "crab": 20, "lobster": 30,
    "shrimp": 8, "octopus": 60, "penguin": 60, "bat": 15,
    "surfboard": 200, "bicycle": 170, "television": 110, "computer monitor": 60,
    "laptop": 40, "keyboard": 45, "computer mouse": 12, "smartphone": 16,
    "tablet": 25, "telephone": 25, "radio": 30, "camera": 12, "headphones": 20,
    "speaker": 35, "microphone": 25, "game controller": 16, "video game console": 40,
    "lamp": 55, "flashlight": 25, "ceiling fan": 110, "air conditioner": 90,
    "refrigerator": 170, "stove": 90, "microwave": 50, "toaster": 30, "kettle": 25,
    "blender": 35, "coffee maker": 35, "washing machine": 85, "dishwasher": 80,
    "vacuum cleaner": 110, "iron": 25, "drill": 25, "hammer": 35, "wrench": 25,
    "screwdriver": 25, "saw": 60, "shovel": 120, "rake": 150, "pliers": 25,
    "scissors": 20, "knife": 20, "fork": 18, "spoon": 18, "plate": 25, "bowl": 15,
    "cup": 12, "mug": 12, "bottle": 25, "backpack": 50, "suitcase": 70,
    "umbrella": 90, "shoe": 30, "boot": 35, "sneaker": 30, "hat": 30, "cap": 28,
    "bicycle helmet": 30, "guitar": 100, "piano": 150, "drum": 60,
    "skateboard": 80, "basketball": 24, "soccer ball": 22, "tennis ball": 7,
    "baseball": 7, "volleyball": 21, "golf ball": 4, "bowling ball": 22,
    "tennis racket": 70, "baseball bat": 85, "dumbbell": 40,
    "chair": 90, "sofa": 200, "bed": 200, "desk": 130, "table": 130, "stool": 60,
    "door": 200, "window": 120, "mirror": 80, "picture frame": 40, "clock": 30,
    "ladder": 200, "bucket": 30, "basket": 35, "trash can": 60, "broom": 120,
    "mop": 120, "plant": 40, "flower": 15, "tree": 500, "leaf": 10,
    "mushroom": 12, "pipe": 100, "battery": 10, "tire": 60, "wheel": 60,
    "car": 450, "bus": 1200, "truck": 600, "motorcycle": 210, "boat": 500,
    "airplane": 3000, "tractor": 400, "train": 2000, "helicopter": 1200,
    "toilet": 70, "sink": 60, "bathtub": 170, "pillow": 60, "blanket": 150,
    "carpet": 300, "cabinet": 180, "shelf": 100, "hanger": 40, "sponge": 10,
    "towel": 70, "toothbrush": 18, "soap": 10, "apple": 8, "banana": 20,
    "orange": 8, "watermelon": 30, "strawberry": 3, "bread": 30, "cake": 30,
    "pizza": 30, "hamburger": 12, "egg": 5, "bottle of water": 25,
    "coffee cup": 12, "teapot": 25, "pot": 30, "pan": 40, "book": 28,
    "newspaper": 55, "pencil": 18, "pen": 15, "glasses": 15, "sunglasses": 15,
    "watch": 5, "ring": 3, "necklace": 25, "glove": 22, "scarf": 30,
    "jacket": 70, "shirt": 70, "dress": 90, "pants": 90, "sock": 22,
    "helmet": 30, "toilet paper": 12, "candle": 15, "light bulb": 8,
    "extension cord": 30, "plug": 8, "cable": 100, "rope": 200, "chain": 60,
    "fire extinguisher": 40, "traffic light": 90, "mailbox": 110, "fence": 180,
}

ELETRICOS = {
    "television", "tv", "computer monitor", "laptop", "keyboard", "computer mouse",
    "smartphone", "tablet", "telephone", "radio", "camera", "headphones", "speaker",
    "microphone", "game controller", "video game console", "lamp", "light bulb",
    "ceiling fan", "air conditioner", "refrigerator", "stove", "microwave",
    "toaster", "kettle", "blender", "coffee maker", "washing machine", "dishwasher",
    "vacuum cleaner", "iron", "drill", "clock", "extension cord", "plug",
    "flashlight", "television remote", "printer", "fan",
}

PETS = {
    "dog", "cat", "bird", "fish", "rabbit", "hamster", "parrot", "turtle",
    "guinea pig", "canary",
}

# rotulo -> frase CLIP
PROMPTS_EXTRA = {
    "bird": ["a photo of a bird", "a small bird perched on a branch", "a wild bird"],
    "dog": ["a photo of a dog", "a pet dog"],
    "cat": ["a photo of a cat", "a pet cat"],
    "fish": ["a photo of a fish", "a pet fish in water"],
    "rabbit": ["a photo of a rabbit", "a bunny"],
    "parrot": ["a photo of a parrot", "a colorful parrot"],
    "hamster": ["a photo of a hamster", "a small rodent pet"],
    "turtle": ["a photo of a turtle", "a tortoise"],
    "television": ["a flat screen television", "a TV set", "a television"],
    "computer monitor": ["a computer monitor", "a computer screen on a desk"],
    "laptop": ["a laptop computer", "an open laptop"],
    "keyboard": ["a computer keyboard", "a computer keyboard with keys"],
    "computer mouse": ["a computer mouse", "a computer mouse with a cable"],
    "smartphone": ["a smartphone", "a cell phone", "a mobile phone"],
    "game controller": ["a video game controller", "a gamepad", "a joystick controller"],
    "video game console": ["a video game console", "a gaming console"],
    "lamp": ["a lamp", "a desk lamp", "a table lamp"],
    "refrigerator": ["a refrigerator", "a fridge"],
    "stove": ["a kitchen stove", "a cooking stove with burners"],
    "microwave": ["a microwave oven"],
    "wrench": ["a wrench tool", "a metal wrench"],
    "whisk": ["a kitchen whisk", "a wire whisk for cooking"],
    "surfboard": ["a surfboard", "a surfboard standing upright"],
    "bicycle": ["a bicycle", "a bike"],
    "basketball": ["a basketball", "an orange basketball ball"],
    "soccer ball": ["a soccer ball", "a football ball"],
    "chair": ["a chair", "a wooden chair"],
    "television remote": ["a TV remote control"],
    "clock": ["a clock", "a wall clock"],
    "camera": ["a photo camera", "a digital camera"],
    "headphones": ["headphones", "wireless headphones"],
    "speaker": ["a speaker", "a loudspeaker"],
    "iron": ["a clothes iron"],
    "toaster": ["a toaster"],
    "kettle": ["a kettle", "an electric kettle"],
    "blender": ["a kitchen blender"],
    "vacuum cleaner": ["a vacuum cleaner"],
    "washing machine": ["a washing machine"],
    "fan": ["an electric fan", "a desk fan"],
    "flashlight": ["a flashlight", "a torch"],
    "air conditioner": ["an air conditioner unit"],
    "coffee maker": ["a coffee maker", "an espresso machine"],
    "microwave oven": ["a microwave oven"],
    "drill": ["a power drill"],
    "printer": ["a printer"],
    "scale": ["a weighing scale"],
    "thermometer": ["a thermometer"],
    "electric shaver": ["an electric shaver"],
    "hair dryer": ["a hair dryer"],
    "power strip": ["a power strip with plugs"],
    "battery": ["a battery", "batteries"],
    "plug": ["an electric plug"],
    "extension cord": ["an extension cord"],
}


def _carregar():
    global _MODEL, _PREPROCESS, _TOKENIZER, _LABELS, _TEXT_FEATS
    if _MODEL is not None:
        return
    _MODEL, _, _PREPROCESS = open_clip.create_model_and_transforms("ViT-B-32", pretrained="openai")
    _MODEL.eval()
    _TOKENIZER = open_clip.get_tokenizer("ViT-B-32")

    labels = sorted(set(TAMANHOS.keys()) | set(PROMPTS_EXTRA.keys()))
    frases = []
    for lb in labels:
        frases.extend(PROMPTS_EXTRA.get(lb, [f"a photo of a {lb}"]))
    _LABELS = labels
    with torch.no_grad():
        txt = _TOKENIZER(frases)
        feats = _MODEL.encode_text(txt)
        feats = feats / feats.norm(dim=-1, keepdim=True)
        _TEXT_FEATS = (feats, labels_rep(frases, labels))


def labels_rep(frases, labels):
    """mapa frase->rotulo para agregacao de max por rotulo."""
    return [labels[i] for i, _ in enumerate(labels) for _ in PROMPTS_EXTRA.get(labels[i], [f"a photo of a {labels[i]}"])]


def _classificar_img(img_bytes) -> list[tuple[str, float]]:
    """Retorna [(rotulo, score_ponderado)] ordenado para uma imagem."""
    _carregar()
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    t = _PREPROCESS(img).unsqueeze(0)
    with torch.no_grad():
        f = _MODEL.encode_image(t)
        f = f / f.norm(dim=-1, keepdim=True)
        sims = (f @ _TEXT_FEATS[0].T)[0]
    feats, lab_of = _TEXT_FEATS
    melhor = {}
    for i, lab in enumerate(lab_of):
        s = float(sims[i])
        if lab not in melhor or s > melhor[lab]:
            melhor[lab] = s
    ranked = sorted(melhor.items(), key=lambda kv: -kv[1])
    return ranked


def classificar(img_bytes, top=5):
    return _classificar_img(img_bytes)[:top]


def decidir(tiles: list[bytes], ref: bytes | None, prompt: str):
    """Decide quais tiles clicar. Retorna (indices, debug) ou (None, motivo)."""
    p = (prompt or "").lower()

    tile_cls = [classificar(t, top=3) for t in tiles]
    debug_tiles = [{k: round(v, 3) for k, v in tc} for tc in tile_cls]

    ref_obj = None
    if ref:
        rc = classificar(ref, top=2)
        ref_obj = rc[0][0] if rc else None

    # ---- regra: tamanho vs referencia
    if ("maiores" in p or "menores" in p) and ref:
        ref_tam = TAMANHOS.get(ref_obj)
        if ref_tam is None:
            return None, f"ref '{ref_obj}' sem tamanho conhecido"
        maiores = "maiores" in p
        escolha = []
        for i, tc in enumerate(tile_cls):
            if not tc:
                continue
            obj, conf = tc[0]
            tam = TAMANHOS.get(obj)
            if tam is None:
                continue
            if maiores and tam > ref_tam * 1.3:
                escolha.append(i)
            elif (not maiores) and tam < ref_tam * 0.75:
                escolha.append(i)
        return escolha, {"regra": "tamanho", "ref": ref_obj, "ref_tam": ref_tam,
                         "tiles": debug_tiles}

    # ---- regra: eletricidade
    if "eletric" in p:
        escolha = [i for i, tc in enumerate(tile_cls)
                   if tc and tc[0][0] in ELETRICOS and tc[0][1] > 0.18]
        return escolha, {"regra": "eletricos", "tiles": debug_tiles}

    # ---- regra: animais de estimacao
    if "estima" in p or ("casa" in p and "animal" in p):
        escolha = [i for i, tc in enumerate(tile_cls)
                   if tc and tc[0][0] in PETS and tc[0][1] > 0.18]
        return escolha, {"regra": "pets", "tiles": debug_tiles}

    return None, "tipo de prompt nao suportado"
