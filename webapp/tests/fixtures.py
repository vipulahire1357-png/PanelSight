"""Synthetic test evidence only. Never used for production generation."""
import io
import numpy as np
from PIL import Image

def image_bytes():
    rng = np.random.default_rng(42)
    pixels = rng.integers(30, 225, (600, 900, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(pixels).save(buf, format="PNG")
    return buf.getvalue()

def primary_response(two=False):
    def label(text, box):
        return dict(text=text, box=box, status="ok", candidates=[], visibility="present",
                    area="visible", absence_evidence=False)
    def ferrule(text, box):
        return dict(text=text, box=box, status="ok", candidates=[])
    def device(name, left, right):
        mid = (left+right)//2
        return dict(type="mcb", box=[250,left,750,right], fraction=1.0, visibility="visible",
            boundary="clear", boundary_evidence="integrated_poles",
            label=label(name,[420,mid-25,580,mid+25]),
            upper=[ferrule(name+"-1",[50,left,200,right])],
            lower=[ferrule(name+"-2",[800,left,950,right])],
            unassigned=[], rows=dict(upper="present",lower="present"))
    devices = [device("Q1", 300, 700)]
    if two:
        devices = [device("Q1", 100, 400), device("Q2", 600, 900)]
    return dict(devices=devices, unassigned=[], issues=[])

