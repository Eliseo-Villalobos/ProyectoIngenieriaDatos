// infra/mongo/01-cfg.js — Inicia el Replica Set de config servers (cfgRS). Persona 3.
// Se corre UNA vez, en PC1, cuando mongo-cfg ya está arriba en las 3 PCs:
//   .\infra\mongo\ejecutar.ps1 01-cfg.js
// (usa la "localhost exception": todavía no hay usuarios; los usuarios del clúster se crean en mongos)

const PC1 = process.env.PC1_IP || "192.168.1.101";
const PC2 = process.env.PC2_IP || "192.168.1.102";
const PC3 = process.env.PC3_IP || "192.168.1.103";

// db.hello() no requiere usuario: setName existe si el replica set ya se inició
if (db.hello().setName) {
  print("cfgRS ya estaba iniciado; no se hace nada.");
} else {
  printjson(rs.initiate({
    _id: "cfgRS", configsvr: true,
    members: [
      { _id: 0, host: `${PC1}:27019` },
      { _id: 1, host: `${PC2}:27019` },
      { _id: 2, host: `${PC3}:27019` }
    ]
  }));
}

print("Esperando PRIMARY...");
for (let i = 0; i < 30 && !db.hello().primary; i++) sleep(1000);
const h = db.hello();
print(`  setName=${h.setName}  primary=${h.primary}`);
print(`  miembros: ${h.hosts.join(", ")}`);
// Para ver el estado de cada miembro (requiere usuario después de crear los del clúster):
//   rs.status().members.map(m => m.name + " " + m.stateStr)
