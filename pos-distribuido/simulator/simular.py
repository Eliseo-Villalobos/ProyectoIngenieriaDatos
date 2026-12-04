"""
simulator/simular.py — Simulador de cajeros concurrentes (Persona 3).

Cada cajero: abre turno → hace N ventas aleatorias (60 % con cliente, 10 % deja reseña) → cierra turno.
Alterna entre las APIs (PC2 y PC3) y, si una no responde o devuelve 503, reintenta en la otra.

Escenarios para la demo:
    python simulator\\simular.py --cajeros 5   --ventas 5                    # decenas  (~25)
    python simulator\\simular.py --cajeros 20  --ventas 20                   # cientos  (~400)
    python simulator\\simular.py --cajeros 50  --ventas 60 --pausa 0.05      # miles    (~3,000)
    python simulator\\simular.py --cajeros 150 --ventas 50 --pausa 0         # estrés   (~7,500)

Agrega --salida docs\\entregable\\pruebas para guardar el resultado en un .txt y un .json.
"""
import argparse
import asyncio
import json
import random
import statistics
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import httpx

ap = argparse.ArgumentParser(description="Simulador de transacciones del POS distribuido")
ap.add_argument("--apis", default="http://192.168.1.102:8000,http://192.168.1.103:8000",
                help="URLs de las APIs separadas por coma")
ap.add_argument("--cajeros", type=int, default=10, help="cajeros concurrentes")
ap.add_argument("--ventas", type=int, default=10, help="ventas por cajero")
ap.add_argument("--pausa", type=float, default=0.2, help="segundos entre ventas de un cajero")
ap.add_argument("--semilla", type=int, default=None, help="semilla para repetir exactamente una corrida")
ap.add_argument("--salida", default=None, help="carpeta donde guardar el resultado (.txt y .json)")
args = ap.parse_args()

APIS = [a.strip().rstrip("/") for a in args.apis.split(",") if a.strip()]
codigos = Counter()                # códigos HTTP de todas las peticiones (incluye reintentos)
resultados = Counter()             # resultado de cada operación de negocio
latencias = {"turno": [], "venta": [], "resena": [], "cerrar": []}
por_api = Counter()
semilla_base = args.semilla if args.semilla is not None else int(time.time())


async def llamar(cli, metodo, ruta, op, **kw):
    """Prueba en las APIs por turnos (2 vueltas). Devuelve la respuesta o None si todas fallan."""
    for intento in range(len(APIS) * 2):
        base = APIS[intento % len(APIS)]
        t = time.perf_counter()
        try:
            r = await cli.request(metodo, base + ruta, timeout=10, **kw)
            codigos[r.status_code] += 1
            if r.status_code != 503 and r.status_code < 500:
                latencias[op].append(time.perf_counter() - t)
                por_api[base] += 1
                return r
        except httpx.HTTPError:
            codigos["sin_conexion"] += 1
        await asyncio.sleep(0.5)
    return None


async def cajero(cli, n):
    rnd = random.Random(semilla_base + n)
    empleado = rnd.randint(1, 150)
    sucursal = ((empleado - 1) % 5) + 1                      # regla del contrato
    r = await llamar(cli, "POST", "/turnos", "turno",
                     json={"empleado_id": empleado, "sucursal_id": sucursal, "caja_num": (n % 4) + 1})
    if not r or r.status_code != 200:
        resultados["turno_fallido"] += 1
        return
    turno = r.json()["turno_id"]
    resultados["turnos_abiertos"] += 1

    for _ in range(args.ventas):
        items = [{"producto_id": rnd.randint(1, 2000), "cantidad": rnd.randint(1, 4)}
                 for _ in range(rnd.randint(1, 6))]
        venta = {"turno_id": turno, "sucursal_id": sucursal, "items": items,
                 "cliente_id": rnd.randint(1, 8000) if rnd.random() < 0.6 else None,
                 "metodo_pago": rnd.choice(["EFECTIVO", "TARJETA", "TRANSFERENCIA"])}
        r = await llamar(cli, "POST", "/ventas", "venta", json=venta)
        if r is None:
            resultados["venta_sin_respuesta"] += 1
        elif r.status_code == 200:
            resultados["venta_ok"] += 1
            if rnd.random() < 0.1:
                rr = await llamar(cli, "POST", "/resenas", "resena",
                                  json={"venta_id": r.json()["_id"], "producto_id": items[0]["producto_id"],
                                        "cliente_id": venta["cliente_id"], "calificacion": rnd.randint(1, 5),
                                        "comentario": "Simulada"})
                resultados["resena_ok" if rr and rr.status_code == 200 else "resena_fallida"] += 1
        elif r.status_code == 409:
            resultados["venta_sin_stock_409"] += 1
        else:
            resultados[f"venta_http_{r.status_code}"] += 1
        await asyncio.sleep(args.pausa * rnd.uniform(0.5, 1.5))

    r = await llamar(cli, "POST", f"/turnos/{turno}/cerrar", "cerrar")
    resultados["turnos_cerrados" if r and r.status_code == 200 else "cierre_fallido"] += 1


def pct(lista, p):
    if not lista:
        return 0.0
    s = sorted(lista)
    return s[min(len(s) - 1, int(len(s) * p))] * 1000


async def main():
    # Revisión previa: ¿qué APIs responden?
    async with httpx.AsyncClient() as c:
        for a in APIS:
            try:
                h = (await c.get(a + "/health", timeout=3)).json()
                print(f"  {a}/health → {h}")
            except Exception as e:
                print(f"  {a}/health → NO RESPONDE ({type(e).__name__})")

    print(f"\nSimulando {args.cajeros} cajeros × {args.ventas} ventas (pausa {args.pausa}s, semilla {semilla_base})...")
    t0 = time.perf_counter()
    limites = httpx.Limits(max_connections=max(200, args.cajeros * 2))
    async with httpx.AsyncClient(limits=limites) as cli:
        await asyncio.gather(*(cajero(cli, i) for i in range(args.cajeros)))
    dur = time.perf_counter() - t0

    todas = [x for v in latencias.values() for x in v]
    lineas = [
        f"Fecha: {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"Parámetros: cajeros={args.cajeros} ventas={args.ventas} pausa={args.pausa} semilla={semilla_base}",
        f"APIs: {', '.join(APIS)}",
        f"Duración: {dur:.1f}s  |  Peticiones exitosas: {len(todas)}  |  {len(todas) / dur:.1f} req/s",
        f"Ventas OK: {resultados['venta_ok']}  |  {resultados['venta_ok'] / dur:.1f} ventas/s",
    ]
    for op, l in latencias.items():
        if l:
            lineas.append(f"Latencia {op:<7} n={len(l):<6} p50 {statistics.median(l) * 1000:6.0f} ms  "
                          f"p95 {pct(l, .95):6.0f} ms  p99 {pct(l, .99):6.0f} ms  máx {max(l) * 1000:6.0f} ms")
    lineas += [f"Resultados: {dict(resultados)}",
               f"Códigos HTTP: {dict(codigos)}",
               f"Peticiones atendidas por API: {dict(por_api)}"]
    texto = "\n".join(lineas)
    print("\n" + texto)

    if args.salida:
        carpeta = Path(args.salida); carpeta.mkdir(parents=True, exist_ok=True)
        nombre = carpeta / f"sim_{datetime.now():%Y%m%d_%H%M%S}_{args.cajeros}x{args.ventas}"
        nombre.with_suffix(".txt").write_text(texto + "\n", encoding="utf-8")
        nombre.with_suffix(".json").write_text(json.dumps({
            "parametros": vars(args) | {"semilla": semilla_base}, "duracion_s": dur,
            "resultados": resultados, "codigos": {str(k): v for k, v in codigos.items()},
            "por_api": por_api,
            "latencia_ms": {op: {"n": len(l), "p50": statistics.median(l) * 1000 if l else 0,
                                 "p95": pct(l, .95), "p99": pct(l, .99)} for op, l in latencias.items()},
        }, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nGuardado en {nombre}.txt / .json")


if __name__ == "__main__":
    asyncio.run(main())
