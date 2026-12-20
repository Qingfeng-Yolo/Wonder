function handler(req) {
  if (req.method !== 'POST') {
    return { status: 405, error: 'Use POST to create or update a user profile.' }
  }

  const caller = atomhouse.caller()
  if (!caller || !caller.id) {
    return { status: 401, error: 'AtomHouse sign-in is required.' }
  }

  const body = req.body || {}
  const displayName = typeof body.display_name === 'string' ? body.display_name.trim() : ''
  const userType = body.user_type
  const allowedTypes = ['child', 'guardian', 'teacher']
  if (!displayName || displayName.length > 200) {
    return { status: 400, error: 'display_name must contain 1 to 200 characters.' }
  }
  if (!allowedTypes.includes(userType)) {
    return { status: 400, error: 'user_type must be child, guardian, or teacher.' }
  }

  const userId = String(caller.id)
  const escapedId = userId.replace(/'/g, "''")
  const existing = atomhouse.query(
    `SELECT user_id FROM users WHERE user_id = '${escapedId}' LIMIT 1`,
  )
  const now = new Date().toISOString()
  const values = {
    display_name: displayName,
    user_type: userType,
    age_group: typeof body.age_group === 'string' && body.age_group.trim() ? body.age_group.trim() : null,
    guardian_user_id: typeof body.guardian_user_id === 'string' && body.guardian_user_id.trim()
      ? body.guardian_user_id.trim()
      : null,
    status: 'active',
    updated_at: now,
  }

  if (existing.rows.length) {
    atomhouse.update('users', { user_id: userId }, values)
    return { status: 'updated', user_id: userId, display_name: displayName }
  }

  atomhouse.insert('users', {
    user_id: userId,
    ...values,
    created_at: now,
  })
  return { status: 'created', user_id: userId, display_name: displayName }
}
