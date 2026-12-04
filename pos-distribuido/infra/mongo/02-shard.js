// infra/mongo/02-shard.js — Inicia el Replica Set de un shard (shardA o shardB) y sus usuarios LOCALES.
// Se corre UNA vez, en PC1, cuando el shard está arriba en las 3 PCs:
//   .\infra\mongo\ejecutar.ps1 02-shard.js              → shardA (puerto 27018)
//   .\infra\mongo\ejecutar.ps1 02-shard.js -Shard B     → shardB (puerto 27020, opcional)
//
// Usuarios locales del shard: los necesita el exporter de Persona 1, que se conecta directo al shard
// (los usuarios creados en mongos viven en los config servers, no en el shard).
// Es seguro volver a correrlo: si ya está iniciado / los usuarios existen, no los duplica.

const PC1 = process.env.PC1_IP || "192.168.1.101";
const PC2 = process.env.PC2_IP || "192.168.1.102";
const PC3 = process.env.PC3_IP || "192.168.1.103";
const NOMBRE = process.env.SHARD_NAME || "shardA";
const PUERTO = process.env.SHARD_PORT || "27018";
const ADMIN_PWD = process.env.MONGO_ADMIN_PASSWORD;
const EXPORTER_PWD = process.env.MONGO_EXPORTER_PASSWORD;
if (!ADMIN_PWD || !EXPORTER_PWD) throw new Error("Faltan MONGO_ADMIN_PASSWORD / MONGO_EXPORTER_PASSWORD");

// db.hello() no requiere usuario: setName existe si el replica set ya se inició
if (db.hello().setName) {
  print(`${NOMBRE} ya estaba iniciado.`);
} else {
  printjson(rs.initiate({
    _id: NOMBRE,
    members: [
      { _id: 0, host: `${PC1}:${PUERTO}`, priority: 2 },   // PC1 preferido como PRIMARY
      { _id: 1, host: `${PC2}:${PUERTO}`, priority: 1 },
      { _id: 2, host: `${PC3}:${PUERTO}`, priority: 1 }
    ]
  }));
}

print("Esperando PRIMARY...");
for (let i = 0; i < 60 && !db.hello().isWritablePrimary; i++) sleep(1000);
if (!db.hello().isWritablePrimary)
  throw new Error("Este nodo no es PRIMARY. Corre el script en la PC cuyo shard sea PRIMARY.");

const admin = db.getSiblingDB("admin");
let autenticado = false;
try { autenticado = admin.auth("shardAdmin", ADMIN_PWD).ok === 1; } catch (e) { /* aún no existe */ }
if (!autenticado) {
  admin.createUser({ user: "shardAdmin", pwd: ADMIN_PWD, roles: ["root"] });   // localhost exception
  admin.auth("shardAdmin", ADMIN_PWD);
  print("usuario shardAdmin creado");
}
if (admin.getUsers({ filter: { user: "exporter" } }).users.length === 0) {
  admin.createUser({ user: "exporter", pwd: EXPORTER_PWD,
    roles: [{ role: "clusterMonitor", db: "admin" }, { role: "read", db: "local" }] });
  print("usuario exporter creado");
}

rs.status().members.forEach(m => print(`  ${m.name}  ${m.stateStr}`));   // 1 PRIMARY + 2 SECONDARY
