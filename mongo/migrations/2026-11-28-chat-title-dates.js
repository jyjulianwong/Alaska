// One-off grant for databases created before 2026-11-28 (new databases get it from
// mongo/init/01-create-users.js). Lets the scheduler prefix chat titles with their
// date (LibreChatDB.prefix_titles_with_date). Safe to re-run: granting a privilege
// the role already has changes nothing.
//
// Run as root, from the repo folder:
//   docker compose exec -T mongodb sh -c 'mongosh --quiet -u root \
//     -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin LibreChat' \
//     < mongo/migrations/2026-11-28-chat-title-dates.js

db.getSiblingDB("LibreChat").grantPrivilegesToRole("alaskaDigest", [
  { resource: { db: "LibreChat", collection: "conversations" }, actions: ["update"] },
]);
print("alaska: alaskaDigest can now update conversations (chat-title dates)");
