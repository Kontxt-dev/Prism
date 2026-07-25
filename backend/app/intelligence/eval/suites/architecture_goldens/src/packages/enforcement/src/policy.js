const ACTION_SCOPE_MAP = {
  send_email: 'email:send',
  read_email: 'email:read',
};

function checkPolicy(action, scopes) {
  if (!action?.name) {
    return { allowed: true };
  }
  const requiredScope = ACTION_SCOPE_MAP[action.name];
  if (!requiredScope) {
    return { allowed: true };
  }
  const hasScope = Array.isArray(scopes) && scopes.includes(requiredScope);
  if (!hasScope) {
    return { allowed: false, reason: `missing_scope:${requiredScope}` };
  }
  return { allowed: true };
}

module.exports = { checkPolicy, ACTION_SCOPE_MAP };
