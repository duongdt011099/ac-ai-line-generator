"""Save matplotlib figures robustly (render to memory, then write the bytes)."""
import io
import os


def save_png(fig, path):
    path = os.path.abspath(path)
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    with open(path, "wb") as f:
        f.write(buf.getvalue())
    return path
