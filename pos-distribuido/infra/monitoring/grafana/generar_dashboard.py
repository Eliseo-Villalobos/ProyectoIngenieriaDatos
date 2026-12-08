"""Genera dashboards/pos-vista-general.json (tablero "POS - Vista general").

Correr despues de cambiar paneles:   python infra/monitoring/grafana/generar_dashboard.py
Grafana lo carga solo (provisioning) al reiniciar o en ~30 s.
"""
import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
panels = []
_id = 0
_y = 0


def _next_id():
    global _id
    _id += 1
    return _id


def fila(titulo):
    global _y
    panels.append({"type": "row", "title": titulo, "id": _next_id(), "collapsed": False,
                   "gridPos": {"h": 1, "w": 24, "x": 0, "y": _y}, "panels": []})
    _y += 1


def panel(tipo, titulo, consultas, x, w, h=7, unidad=None, mapeos=None, umbrales=None,
          descripcion="", decimales=None, apilado=False):
    targets = [{"datasource": DS, "expr": e, "legendFormat": l, "refId": chr(65 + i)}
               for i, (e, l) in enumerate(consultas)]
    defaults = {"color": {"mode": "thresholds" if tipo == "stat" else "palette-classic"},
                "thresholds": {"mode": "absolute",
                               "steps": umbrales or [{"color": "green", "value": None}]}}
    if unidad:
        defaults["unit"] = unidad
    if decimales is not None:
        defaults["decimals"] = decimales
    if mapeos:
        defaults["mappings"] = mapeos
    if tipo == "timeseries":
        defaults["custom"] = {"lineWidth": 2, "fillOpacity": 12, "showPoints": "never",
                              "spanNulls": False,
                              "stacking": {"mode": "normal" if apilado else "none"}}
    p = {"type": tipo, "title": titulo, "id": _next_id(), "datasource": DS,
         "description": descripcion, "targets": targets,
         "gridPos": {"h": h, "w": w, "x": x, "y": _y},
         "fieldConfig": {"defaults": defaults, "overrides": []}}
    if tipo == "stat":
        p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "colorMode": "background", "graphMode": "none", "textMode": "value_and_name",
                        "justifyMode": "center", "orientation": "auto"}
    else:
        p["options"] = {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                        "tooltip": {"mode": "multi", "sort": "desc"}}
    panels.append(p)


def bajar(h):
    global _y
    _y += h


ARRIBA = [{"type": "value", "options": {"0": {"text": "CAIDO", "color": "red"},
                                        "1": {"text": "ARRIBA", "color": "green"}}}]
ROL = [{"type": "value", "options": {"0": {"text": "PRIMARIO", "color": "green"},
                                     "1": {"text": "REPLICA", "color": "blue"}}}]
HILO = [{"type": "value", "options": {"0": {"text": "DETENIDO", "color": "red"},
                                      "1": {"text": "CORRIENDO", "color": "green"}}}]
ROJO_EN_0 = [{"color": "red", "value": None}, {"color": "green", "value": 1}]

# ---------------------------------------------------------------- Estado general
fila("Estado general")
panel("stat", "Bases de datos", [
    ("max by (nodo) (mysql_up)", "{{nodo}}"),
    ("max by (nodo) (pg_up)", "{{nodo}}"),
    ("max by (nodo) (mongodb_up)", "{{nodo}}"),
], 0, 12, h=5, mapeos=ARRIBA, umbrales=ROJO_EN_0,
    descripcion="1 = el exporter se conecta a la base. Sin datos = el exporter o la PC no responde.")
panel("stat", "Exporters y servicios alcanzables", [("up", "{{job}} {{nodo}}")], 12, 12, h=5,
      mapeos=ARRIBA, umbrales=ROJO_EN_0,
      descripcion="up=0: Prometheus no puede leer ese target (PC apagada, firewall o servicio caido).")
bajar(5)
panel("stat", "Ventas por segundo", [('sum(rate(pos_ventas_total{resultado="ok"}[1m]))', "ventas/s")],
      0, 6, h=5, decimales=1)
panel("stat", "Ventas rechazadas (5 min)",
      [('sum(increase(pos_ventas_total{resultado!="ok"}[5m]))', "rechazadas")], 6, 6, h=5,
      decimales=0, umbrales=[{"color": "green", "value": None}, {"color": "orange", "value": 1},
                              {"color": "red", "value": 50}])
panel("stat", "Cola de reintentos (Mongo)", [("max(pos_cola_reintentos)", "pendientes")], 12, 6, h=5,
      decimales=0, umbrales=[{"color": "green", "value": None}, {"color": "orange", "value": 1}])
panel("stat", "Latencia p95 API", [
    ("histogram_quantile(0.95, sum by (le) (rate(pos_db_latencia_segundos_bucket[1m])))", "p95")],
    18, 6, h=5, unidad="s", decimales=3,
    umbrales=[{"color": "green", "value": None}, {"color": "orange", "value": 0.3},
              {"color": "red", "value": 1}])
bajar(5)

# ---------------------------------------------------------------- MySQL
fila("MySQL - replicacion (Persona 1)")
panel("stat", "Rol de cada nodo", [("max by (nodo) (mysql_global_variables_super_read_only)", "{{nodo}}")],
      0, 6, h=6, mapeos=ROL, umbrales=[{"color": "green", "value": None}],
      descripcion="PRIMARIO = acepta escrituras. REPLICA = super_read_only activo.")
panel("stat", "Hilos de replicacion", [
    ("max by (nodo) (mysql_slave_status_replica_io_running)", "IO {{nodo}}"),
    ("max by (nodo) (mysql_slave_status_replica_sql_running)", "SQL {{nodo}}"),
], 6, 6, h=6, mapeos=HILO, umbrales=ROJO_EN_0,
    descripcion="Solo la replica tiene estos hilos. Ambos deben estar CORRIENDO.")
panel("timeseries", "Retraso de la replica", [
    ("max by (nodo) (mysql_slave_status_seconds_behind_source)", "{{nodo}}")], 12, 12, h=6,
    unidad="s", descripcion="Segundos que la replica va atras del primario. Sube cuando PC3 pierde red.")
bajar(6)
panel("timeseries", "Consultas por segundo", [
    ("sum by (nodo) (rate(mysql_global_status_queries[1m]))", "{{nodo}}")], 0, 8, unidad="ops")
panel("timeseries", "Escrituras por segundo", [
    ('sum by (nodo) (rate(mysql_global_status_commands_total{command=~"insert|update|delete"}[1m]))',
     "{{nodo}}")], 8, 8, unidad="ops",
    descripcion="En la replica, las escrituras llegan por replicacion: deben seguir al primario.")
panel("timeseries", "Conexiones abiertas", [
    ("max by (nodo) (mysql_global_status_threads_connected)", "{{nodo}}")], 16, 8)
bajar(7)

# ---------------------------------------------------------------- API
fila("API y proceso de venta (Persona 2)")
panel("timeseries", "Ventas por resultado", [
    ("sum by (resultado) (rate(pos_ventas_total[1m]))", "{{resultado}}")], 0, 12, unidad="ops",
    apilado=True)
panel("timeseries", "Latencia p95 por base de datos", [
    ("histogram_quantile(0.95, sum by (le, db) (rate(pos_db_latencia_segundos_bucket[1m])))", "{{db}}")],
    12, 12, unidad="s")
bajar(7)
panel("timeseries", "Consistencia eventual: pendientes de reintento", [
    ("max by (nodo) (pos_compensaciones_pendientes)", "cancelaciones MySQL {{nodo}}"),
    ("max by (nodo) (pos_cola_reintentos)", "escrituras Mongo {{nodo}}")], 0, 12, decimales=0,
    descripcion="Operaciones que fallaron porque una base no respondia y la API reintenta sola. "
                "Si sube durante una falla y regresa a 0, el sistema volvio a quedar consistente.")
panel("timeseries", "Compensaciones de la saga", [
    ("sum by (accion, resultado) (increase(pos_compensaciones_total[1m]))", "{{accion}} {{resultado}}")],
    12, 12, decimales=0,
    descripcion="cancelar_venta / devolver_stock: ok, fallida (se encola) y reintento_ok (la cola la resolvio).")
bajar(7)

# ---------------------------------------------------------------- PostgreSQL y Mongo
fila("PostgreSQL (Persona 2) y MongoDB (Persona 3)")
panel("timeseries", "Retraso del standby PostgreSQL", [
    ("max by (nodo) (pg_replication_lag_seconds)", "{{nodo}}")], 0, 8, unidad="s")
panel("timeseries", "Conexiones PostgreSQL", [
    ("sum by (nodo) (pg_stat_activity_count)", "{{nodo}}")], 8, 8)
panel("timeseries", "Operaciones MongoDB por segundo", [
    ("sum by (nodo) (rate(mongodb_op_counters_total[1m]))", "{{nodo}}")], 16, 8, unidad="ops")
bajar(7)

# ---------------------------------------------------------------- Hosts
fila("Computadoras (windows_exporter)")
panel("timeseries", "CPU usada", [
    ('100 - avg by (nodo) (rate(windows_cpu_time_seconds_total{mode="idle"}[1m])) * 100', "{{nodo}}")],
    0, 12, unidad="percent")
# windows_exporter >= 0.30 movio la RAM al colector "memory" (windows_os_physical_memory_* ya no existe)
panel("timeseries", "RAM usada", [
    ("max by (nodo) (100 * (1 - windows_memory_physical_free_bytes / windows_memory_physical_total_bytes))",
     "{{nodo}}")], 12, 12, unidad="percent")
bajar(7)

dashboard = {
    "uid": "pos-vista-general",
    "title": "POS - Vista general",
    "tags": ["pos", "mysql", "postgres", "mongodb"],
    "timezone": "browser",
    "refresh": "5s",
    "time": {"from": "now-30m", "to": "now"},
    "schemaVersion": 39,
    "version": 1,
    "editable": True,
    "panels": panels,
}

destino = Path(__file__).parent / "dashboards" / "pos-vista-general.json"
destino.parent.mkdir(exist_ok=True)
destino.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"Generado {destino} ({len(panels)} paneles)")
