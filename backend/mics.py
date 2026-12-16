"""Qual microfone está sendo usado, lido do CoreAudio do macOS (só leitura, não abre o microfone)."""

import ctypes as C

SISTEMA = 1
TEAMS = "com.microsoft.teams"


class _Endereco(C.Structure):
    _fields_ = [("selector", C.c_uint32), ("scope", C.c_uint32), ("element", C.c_uint32)]


def resumo_microfones(entradas, padrao, processos, pid_gravador):
    """`entradas` é {id: (nome, transporte)}. Dispositivos virtuais e agregados não contam como
    "outro microfone": o Teams cria os dele e o aviso viraria alarme falso."""
    reais = {d for d, (_, transporte) in entradas.items() if transporte not in ("virt", "grup")}
    gravador = [
        d for p in processos if pid_gravador and p["pid"] == pid_gravador for d in p["entradas"] if d in reais
    ]
    usado = gravador[0] if gravador else padrao
    teams = [
        d
        for p in processos
        if p["rodando"] and p["bundle"].lower().startswith(TEAMS)
        for d in p["entradas"]
        if d in reais
    ]
    outro = entradas[teams[0]][0] if teams and usado not in teams else None
    return {"mic": entradas[usado][0] if usado in entradas else None, "teams_outro_mic": outro}


def _frameworks():
    ca = C.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ca.AudioObjectGetPropertyDataSize.argtypes = [
        C.c_uint32, C.POINTER(_Endereco), C.c_uint32, C.c_void_p, C.POINTER(C.c_uint32)
    ]
    ca.AudioObjectGetPropertyData.argtypes = [
        C.c_uint32, C.POINTER(_Endereco), C.c_uint32, C.c_void_p, C.POINTER(C.c_uint32), C.c_void_p
    ]
    cf.CFStringGetCString.argtypes = [C.c_void_p, C.c_char_p, C.c_long, C.c_uint32]
    cf.CFRelease.argtypes = [C.c_void_p]
    return ca, cf


def _codigo(texto):
    return int.from_bytes(texto.encode(), "big")


def _ler(ca, objeto, propriedade, escopo="glob"):
    endereco = _Endereco(_codigo(propriedade), _codigo(escopo), 0)
    tamanho = C.c_uint32(0)
    if ca.AudioObjectGetPropertyDataSize(objeto, C.byref(endereco), 0, None, C.byref(tamanho)):
        return b""
    buf = C.create_string_buffer(tamanho.value or 1)
    if ca.AudioObjectGetPropertyData(objeto, C.byref(endereco), 0, None, C.byref(tamanho), buf):
        return b""
    return buf.raw[: tamanho.value]


def _numeros(ca, objeto, propriedade, escopo="glob"):
    dados = _ler(ca, objeto, propriedade, escopo)
    return [int.from_bytes(dados[i : i + 4], "little") for i in range(0, len(dados) - 3, 4)]


def _texto(ca, cf, objeto, propriedade):
    dados = _ler(ca, objeto, propriedade)
    if len(dados) < C.sizeof(C.c_void_p):
        return ""
    ref = C.c_void_p.from_buffer_copy(dados)
    if not ref.value:
        return ""
    buf = C.create_string_buffer(512)
    ok = cf.CFStringGetCString(ref, buf, len(buf), 0x08000100)
    cf.CFRelease(ref)
    return buf.value.decode("utf-8", "replace") if ok else ""


def microfones_em_uso(pid_gravador=None):
    try:
        ca, cf = _frameworks()
        entradas = {
            d: (_texto(ca, cf, d, "lnam"), _ler(ca, d, "tran")[::-1].decode("latin-1"))
            for d in _numeros(ca, SISTEMA, "dev#")
            if _ler(ca, d, "stm#", "inpt")
        }
        padrao = next(iter(_numeros(ca, SISTEMA, "dIn ")), None)
        processos = []
        for p in _numeros(ca, SISTEMA, "prs#"):
            processos.append(
                {
                    "pid": next(iter(_numeros(ca, p, "ppid")), None),
                    "bundle": _texto(ca, cf, p, "pbid"),
                    "rodando": any(_numeros(ca, p, "piri")),
                    "entradas": _numeros(ca, p, "pdv#", "inpt"),
                }
            )
        return resumo_microfones(entradas, padrao, processos, pid_gravador)
    except OSError:
        return {"mic": None, "teams_outro_mic": None}
