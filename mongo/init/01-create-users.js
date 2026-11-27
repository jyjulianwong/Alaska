// Runs once, on the first start of an empty Mongo data directory (the official
// image's /docker-entrypoint-initdb.d hook), authenticated as the root user.
// Changing a password later: see ops/restore.md "Rotating Mongo passwords".
//
// Least privilege per client:
//   librechat      readWrite on LibreChat              (the app)
//   alaska_digest  find on LibreChat, insert/update on memoryentries only
//                  (the nightly job: reads chats, writes `yesterday`/`this_week`)
//   alaska_space   find on users, find/insert/update on memoryentries
//                  (space-mcp: writes the `space` memory entry)
//   alaska_backup  built-in `backup` role               (ops/backup.sh mongodump)

const env = process.env;
const app = db.getSiblingDB("LibreChat");

app.createUser({
  user: "librechat",
  pwd: env.MONGO_LIBRECHAT_PASSWORD,
  roles: [{ role: "readWrite", db: "LibreChat" }],
});

app.createRole({
  role: "alaskaDigest",
  privileges: [
    {
      resource: { db: "LibreChat", collection: "" },
      actions: ["find", "listCollections", "listIndexes"],
    },
    {
      // LibreChat v0.8.9: model MemoryEntry -> collection `memoryentries`.
      resource: { db: "LibreChat", collection: "memoryentries" },
      actions: ["find", "insert", "update"],
    },
  ],
  roles: [],
});

app.createUser({
  user: "alaska_digest",
  pwd: env.MONGO_DIGEST_PASSWORD,
  roles: [{ role: "alaskaDigest", db: "LibreChat" }],
});

app.createRole({
  role: "alaskaSpace",
  privileges: [
    { resource: { db: "LibreChat", collection: "users" }, actions: ["find"] },
    {
      resource: { db: "LibreChat", collection: "memoryentries" },
      actions: ["find", "insert", "update"],
    },
  ],
  roles: [],
});

app.createUser({
  user: "alaska_space",
  pwd: env.MONGO_SPACE_PASSWORD,
  roles: [{ role: "alaskaSpace", db: "LibreChat" }],
});

db.getSiblingDB("admin").createUser({
  user: "alaska_backup",
  pwd: env.MONGO_BACKUP_PASSWORD,
  roles: [{ role: "backup", db: "admin" }],
});

print("alaska: created users librechat, alaska_digest, alaska_space, alaska_backup");
