// Runs once, on the first start of an empty Mongo data directory (the official
// image's /docker-entrypoint-initdb.d hook), authenticated as the root user.
// Changing a password later: see ops/restore.md "Rotating Mongo passwords".
//
// Multi-user: every registered LibreChat account gets its own digest, notes, space
// and memory (src/alaska/librechat/db.py:all_user_emails) — there is no separate
// "owner" role. These roles are per-collection, not per-user-document, because
// Mongo has no document-level RBAC; the actual per-user boundary is enforced in
// application code (every write/read is keyed by the email LibreChat forwards or
// the digest discovers), not by these grants.
//
// Least privilege per client:
//   librechat      readWrite on LibreChat              (the app)
//   alaska_digest  find on LibreChat, insert/update on memoryentries, update on
//                  conversations (the scheduler: reads every user's chats, writes
//                  their `yesterday`/`this_week`/`now`, prefixes chat titles with
//                  their date)
//   alaska_space   find on users, find/insert/update on memoryentries
//                  (space-mcp: writes each user's own `space` memory entry)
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
    {
      // Chat-title dates (LibreChatDB.prefix_titles_with_date). Update only: no
      // insert or remove. Existing databases: mongo/migrations/.
      resource: { db: "LibreChat", collection: "conversations" },
      actions: ["update"],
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
