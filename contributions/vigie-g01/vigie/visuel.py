import io
import math

from PIL import Image
from playwright.async_api import async_playwright

HEXA = '0123456789ABCDEF'


async def modeles_visuels():
    # La planche est générée hors ligne avec la même police que le dessin du site.
    async with async_playwright() as playwright:
        navigateur = await playwright.chromium.launch()
        page = await navigateur.new_page(viewport={'width': 580, 'height': 500}, device_scale_factor=1)
        await page.set_content('<style>body{margin:0;background:white}canvas{display:block}</style>')
        debut, pas = await page.evaluate('''alphabet => {
            let debut, pas;
            for (const lettre of alphabet) {
                const canvas = document.createElement('canvas');
                canvas.width = 560; canvas.height = 30;
                document.body.append(canvas);
                const c = canvas.getContext('2d');
                const prefixe = 'Contrôle visuel : ';
                c.font = "18px 'DejaVu Sans Mono', monospace";
                c.fillStyle = '#555';
                c.fillText(prefixe + lettre.repeat(8), 4, 21);
                debut = 4 + c.measureText(prefixe).width;
                pas = c.measureText(lettre).width;
            }
            return [debut, pas];
        }''', HEXA)
        planche = await page.screenshot(clip={'x': 0, 'y': 0, 'width': 560, 'height': 480})
        await navigateur.close()
    boites = [(math.floor(debut + n * pas), 2, math.floor(debut + (n + 1) * pas), 25) for n in range(8)]
    with Image.open(io.BytesIO(planche)) as image:
        modeles = [tuple(masque(image.crop(tuple(coord + (index * 30 if i % 2 else 0) for i, coord in enumerate(boite))))
                         for index in range(16)) for boite in boites]
    return boites, modeles


def masque(image):
    return tuple(p < 200 for p in image.convert('L').get_flattened_data())


def lire_visuel(image, zone, modeles_visuels):
    cadre = image.crop(zone)
    boites, modeles = modeles_visuels
    candidats = []
    for dx, dy in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):
        caracteres, cout = [], 0
        for (x1, y1, x2, y2), lettres in zip(boites, modeles):
            lu = masque(cadre.crop((x1 + dx, y1 + dy, x2 + dx, y2 + dy)))
            distance, indice = min((sum(a != b for a, b in zip(lu, glyphe)), i) for i, glyphe in enumerate(lettres))
            caracteres.append(HEXA[indice])
            cout += distance
        candidats.append((cout, ''.join(caracteres)))
    cout, texte = min(candidats)
    return texte if cout <= 120 else None
