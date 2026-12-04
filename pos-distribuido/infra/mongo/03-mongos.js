// infra/mongo/03-mongos.js — Alta del shard, usuarios del clúster, sharding e índices. Persona 3.
// Se corre en PC1 cuando mongos está arriba en PC1 y PC2:
//   .\infra\mongo\ejecutar.ps1 03-mongos.js
// Si levantaron shardB (opcional), corran DESPUÉS:
//   .\infra\mongo\ejecutar.ps1 03-mongos.js -Shard B
// Es seguro volver a correrlo.

const PC1 = process.env.PC1_IP || "192.168.1.101";
const PC2 = process.env.PC2_IP || "192.168.1.102";
const PC3 = process.env.PC3_IP || "192.168.1.103";
const ADMIN_PWD = process.env.MONGO_ADMIN_PASSWORD;
const APP_PWD = process.env.MONGO_APP_PASSWORD;
const EXPORTER_PWD = process.env.MONGO_EXPORTER_PASSWORD;
const AGREGAR_B = process.env.SHARD_NAME === "shardB";
if (!ADMIN_PWD || !APP_PWD || !EXPORTER_PWD)
  throw new Error("Faltan MONGO_ADMIN_PASSWORD / MONGO_APP_PASSWORD / MONGO_EXPORTER_PASSWORD");

const admin = db.getSiblingDB("admin");

// ---- 1) Primer usuario (localhost exception) y autenticación
let autenticado = false;
try { autenticado = admin.auth("admin", ADMIN_PWD).ok === 1; } catch (e) { /* aún no existe */ }
if (!autenticado) {
  admin.createUser({ user: "admin", pwd: ADMIN_PWD, roles: ["root"] });
  admin.auth("admin", ADMIN_PWD);
  print("usuario admin creado");
}

// ---- 2) Alta de shards
const shards = admin.runCommand({ listShards: 1 }).shards.map(s => s._id);
if (!shards.includes("shardA")) {
  printjson(sh.addShard(`shardA/${PC1}:27018,${PC2}:27018,${PC3}:27018`));
}
if (AGREGAR_B && !shards.includes("shardB")) {
  printjson(sh.addShard(`shardB/${PC1}:27020,${PC2}:27020,${PC3}:27020`));
}

// ---- 3) Usuarios del clúster (mínimo privilegio)
function crearUsuario(user, pwd, roles) {
  if (admin.getUsers({ filter: { user } }).users.length === 0) {
    admin.createUser({ user, pwd, roles });
    print(`usuario ${user} creado`);
  }
}
crearUsuario("pos_app", APP_PWD, [{ role: "readWrite", db: "pos_docs" }]);               // la API
crearUsuario("exporter", EXPORTER_PWD,                                                    // Prometheus
  [{ role: "clusterMonitor", db: "admin" }, { role: "read", db: "local" }]);

// ---- 4) Sharding: tickets y eventos (las que más crecen) con clave hashed
sh.enableSharding("pos_docs");
const cfg = db.getSiblingDB("config");
function shardear(ns, clave) {
  if (!cfg.collections.findOne({ _id: ns })) {
    printjson(sh.shardCollection(ns, clave));
  } else {
    print(`${ns} ya estaba shardeada`);
  }
}
shardear("pos_docs.tickets", { _id: "hashed" });    // _id = venta_id
shardear("pos_docs.eventos", { _id: "hashed" });

// ---- 5) Índices
const d = db.getSiblingDB("pos_docs");
d.catalogo_productos.createIndex({ nombre: "text", descripcion: "text", marca: "text" },
                                 { default_language: "spanish", name: "busqueda_texto" });
d.catalogo_productos.createIndex({ categoria: 1 });
d.promociones.createIndex({ producto_ids: 1, inicio: 1, fin: 1 });
d.tickets.createIndex({ sucursal_id: 1, fecha: -1 });
d.eventos.createIndex({ venta_id: 1 });
d.eventos.createIndex({ tipo: 1, fecha: -1 });
d.resenas.createIndex({ producto_id: 1 });
d.alertas_inventario.createIndex({ sucursal_id: 1, atendida: 1 });

printjson(sh.status());   // en modo script hay que imprimirlo
