"""Render the original Kitchen Index cookbook mark with Pillow."""

from pathlib import Path

from PIL import Image, ImageDraw


def render():
    # Draw at twice the output size to keep the book seam and spoon smooth.
    image = Image.new("RGB", (512, 512), "#142e25")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((26, 26, 485, 485), radius=77, fill="#204438")
    draw.rounded_rectangle((41, 41, 470, 470), radius=63, outline="#305648", width=3)

    # The cover extends below the cream pages and meets at the center seam.
    draw.rounded_rectangle((88, 148, 423, 384), radius=22, fill="#102920")
    draw.rounded_rectangle((90, 137, 421, 369), radius=19, fill="#d2a65c")
    draw.polygon([(102, 143), (126, 129), (172, 123), (204, 128), (228, 137),
                  (246, 149), (246, 351), (222, 339), (192, 332), (164, 330),
                  (130, 333), (102, 342)], fill="#fcf0d1")
    draw.polygon([(266, 149), (284, 137), (308, 128), (340, 123), (386, 129),
                  (409, 143), (409, 342), (381, 333), (347, 330), (319, 332),
                  (289, 339), (266, 351)], fill="#f2dcb0")
    draw.line((256, 153, 256, 353), fill="#8f6b3c", width=6)

    # The recipe lines and the contrasting spoon read at small icon sizes.
    draw.rounded_rectangle((129, 191, 219, 204), radius=6, fill="#516c56")
    draw.rounded_rectangle((129, 222, 219, 235), radius=6, fill="#516c56")
    draw.rounded_rectangle((129, 253, 190, 266), radius=6, fill="#516c56")
    draw.rounded_rectangle((329, 210, 349, 304), radius=10, fill="#254739")
    draw.ellipse((311, 159, 367, 235), fill="#254739")

    return image.resize((256, 256), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    render().save(root / "plugin.video.kitchenindex/resources/icon.png", optimize=True)
