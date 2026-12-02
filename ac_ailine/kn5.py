"""Minimal reader for Assetto Corsa .kn5 model files.

Only what is needed for AI-line generation is extracted:
  * every mesh's triangles in WORLD coordinates (+ mesh name)
  * every dummy (base node) world matrix, e.g. AC_START_0, AC_TIME_0_L

Layout (little endian):
  "sc6969" | int version | [int unknown if version > 5]
  int texCount   { int type; str name; int size; byte[size] }
  int matCount   { str name; str shader; byte blend; byte alphaTested;
                   [int depthMode if version > 4];
                   int propCount { str name; float v; float[9] (36 bytes) }
                   int texSlotCount { str sampler; int slot; str texture } }
  node (recursive):
     int class; str name; int childCount; byte active
     class 1 (dummy): float[16] matrix (row-major, translation in row 3)
     class 2 (mesh):  byte castShadows, isVisible, isTransparent
                      int vCount { float pos[3], nrm[3], uv[2], tangent[3] }
                      int iCount { uint16 }
                      int materialId; int layer; float lodIn, lodOut;
                      float sphere[3]; float radius; byte renderable
     class 3 (skinned): 3 bytes; int boneCount { str name; float[16] }
                      int vCount { 44 bytes + float weights[4] + float idx[4] }
                      int iCount { uint16 }; int materialId; int layer;
                      float lodIn, lodOut
     children...
Mesh vertices are relative to the parent dummy's world matrix.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np


class Kn5Error(Exception):
    pass


@dataclass
class Mesh:
    name: str
    vertices: np.ndarray  # (n,3) world space
    indices: np.ndarray   # (m,3) int32


@dataclass
class Kn5Model:
    version: int
    meshes: list[Mesh] = field(default_factory=list)
    dummies: dict[str, np.ndarray] = field(default_factory=dict)  # name -> 4x4 world
    dummy_at: dict[str, tuple] = field(default_factory=dict)     # name -> (file offset of its local matrix, parent world)


class _Buf:
    def __init__(self, data: bytes):
        self.d = data
        self.o = 0

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.d, self.o)[0]
        self.o += 4
        return v

    def f32(self) -> float:
        v = struct.unpack_from("<f", self.d, self.o)[0]
        self.o += 4
        return v

    def byte(self) -> int:
        v = self.d[self.o]
        self.o += 1
        return v

    def skip(self, n: int):
        self.o += n
        if self.o > len(self.d):
            raise Kn5Error("unexpected end of file (file may be encrypted/protected)")

    def string(self) -> str:
        n = self.i32()
        if n < 0 or n > 10_000:
            raise Kn5Error(f"bad string length {n} at offset {self.o - 4} "
                           "(file may be encrypted/protected or an unsupported version)")
        s = self.d[self.o:self.o + n]
        self.o += n
        return s.decode("utf-8", errors="replace")

    def floats(self, n: int) -> np.ndarray:
        a = np.frombuffer(self.d, dtype="<f4", count=n, offset=self.o)
        self.o += 4 * n
        return a


def read_kn5(path: str, mesh_filter=None, read_meshes: bool = True) -> Kn5Model:
    """Read a kn5. mesh_filter(name)->bool selects which meshes to keep."""
    import mmap
    with open(path, "rb") as f:
        try:
            data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)  # no 1 GB RAM copy for huge kn5s
        except (ValueError, OSError):
            data = f.read()
    b = _Buf(data)
    if data[:6] != b"sc6969":
        raise Kn5Error(f"{path}: not a kn5 file")
    b.o = 6
    version = b.i32()
    if version > 5:
        b.i32()
    model = Kn5Model(version=version)

    # textures
    for _ in range(b.i32()):
        b.i32()
        b.string()
        size = struct.unpack_from("<I", data, b.o)[0]
        b.o += 4
        b.skip(size)

    # materials
    for _ in range(b.i32()):
        b.string()
        b.string()
        b.skip(2)
        if version > 4:
            b.i32()
        for _ in range(b.i32()):
            b.string()
            b.skip(4 + 36)
        for _ in range(b.i32()):
            b.string()
            b.i32()
            b.string()

    identity = np.eye(4)

    def read_node(parent_world: np.ndarray):
        cls = b.i32()
        name = b.string()
        n_children = b.i32()
        b.byte()  # active
        world = parent_world
        if cls == 1:
            model.dummy_at[name] = (b.o, parent_world)
            local = b.floats(16).astype(np.float64).reshape(4, 4)
            world = local @ parent_world
            model.dummies[name] = world
        elif cls == 2:
            b.skip(3)
            vc = b.i32()
            vstart = b.o
            b.skip(vc * 44)
            ic = b.i32()
            istart = b.o
            b.skip(ic * 2)
            b.skip(4 + 29)
            if read_meshes and (mesh_filter is None or mesh_filter(name)) and ic >= 3:
                v = np.frombuffer(data, "<f4", vc * 11, vstart).reshape(vc, 11)[:, :3]
                v = v.astype(np.float64)
                vw = np.c_[v, np.ones(vc)] @ parent_world
                idx = np.frombuffer(data, "<u2", ic, istart).astype(np.int32)
                idx = idx[: (ic // 3) * 3].reshape(-1, 3)
                model.meshes.append(Mesh(name, vw[:, :3], idx))
        elif cls == 3:
            b.skip(3)
            for _ in range(b.i32()):
                b.string()
                b.skip(64)
            vc = b.i32()
            b.skip(vc * 76)
            ic = b.i32()
            b.skip(ic * 2)
            b.skip(4 + 12)
        else:
            raise Kn5Error(f"unknown node class {cls} at offset {b.o} "
                           "(file may be encrypted/protected)")
        for _ in range(n_children):
            read_node(world)

    read_node(identity)
    return model
