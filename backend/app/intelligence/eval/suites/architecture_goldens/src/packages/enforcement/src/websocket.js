// SDK enforcement stub — revokedTokens cache updates.

const revokedTokens = new Set();

function verifyRevocationPayload(payload) {
  return Boolean(payload && payload.sig && payload.token_id);
}

function onRevoked(payload) {
  if (!verifyRevocationPayload(payload)) return;
  revokedTokens.add(payload.token_id);
}

module.exports = { revokedTokens, onRevoked, verifyRevocationPayload };
