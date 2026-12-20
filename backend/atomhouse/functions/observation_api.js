function handler(req) {
  const caller = atomhouse.caller()
  if (!caller || !caller.id) return { status: 401, error: 'AtomHouse sign-in is required.' }

  const userId = String(caller.id)
  const body = req.body || {}
  const action = body.action || req.query.action
  const now = new Date().toISOString()

  function esc(value) {
    return String(value).replace(/'/g, "''")
  }

  function rows(sql) {
    const result = atomhouse.query(sql)
    return result.rows.map((row) => Object.fromEntries(
      result.columns.map((column, index) => [typeof column === 'string' ? column : column.name, row[index]]),
    ))
  }

  function addMessage(observationId, speaker, content) {
    atomhouse.insert('agent_messages', {
      message_id: `msg_${Date.now()}_${Math.floor(Math.random() * 1000000)}`,
      user_id: userId,
      observation_id: observationId,
      speaker,
      content,
      created_at: new Date().toISOString(),
    })
  }

  if (action === 'list') {
    const limit = Math.max(1, Math.min(100, Number(body.limit || req.query.limit || 30)))
    const status = body.status || req.query.status
    const statusFilter = status ? ` AND status = '${esc(status)}'` : ''
    return { items: rows(`SELECT * FROM observations WHERE user_id = '${esc(userId)}'${statusFilter} ORDER BY created_at DESC LIMIT ${limit}`) }
  }

  if (action === 'get') {
    if (!body.observation_id && !req.query.observation_id) return { status: 400, error: 'observation_id is required.' }
    const observationId = body.observation_id || req.query.observation_id
    const observation = rows(`SELECT * FROM observations WHERE user_id = '${esc(userId)}' AND observation_id = '${esc(observationId)}' LIMIT 1`)[0]
    if (!observation) return { status: 404, error: 'Observation not found.' }
    observation.media = rows(`SELECT media_id, media_type, content_type, object_key, size_bytes, uploaded_at FROM media WHERE user_id = '${esc(userId)}' AND observation_id = '${esc(observationId)}'`)
    observation.messages = rows(`SELECT message_id, speaker, content, created_at FROM agent_messages WHERE user_id = '${esc(userId)}' AND observation_id = '${esc(observationId)}' ORDER BY created_at`)
    return observation
  }

  if (action === 'garden') {
    return { items: rows(`SELECT * FROM garden_entries WHERE user_id = '${esc(userId)}' ORDER BY added_at`) }
  }

  if (action === 'message') {
    const observationId = body.observation_id
    const content = typeof body.content === 'string' ? body.content.trim() : ''
    if (!observationId || !content || content.length > 2000) {
      return { status: 400, error: 'observation_id and content (1 to 2000 characters) are required.' }
    }
    const observation = rows(`SELECT observation_id, status FROM observations WHERE user_id = '${esc(userId)}' AND observation_id = '${esc(observationId)}' LIMIT 1`)[0]
    if (!observation) return { status: 404, error: 'Observation not found.' }
    addMessage(observationId, 'child', content)
    const reply = '谢谢你告诉我！我们可以把这个发现先记下来，再一起看看它有哪些特别的地方。'
    addMessage(observationId, 'agent', reply)
    return { observation_id: observationId, reply, simulated: true }
  }

  if (action === 'media_register') {
    const media = body.media || {}
    if (!media.capture_id || !media.object_key || !media.media_type || !media.content_type || !Number.isFinite(Number(media.size_bytes))) {
      return { status: 400, error: 'media.capture_id, object_key, media_type, content_type, and size_bytes are required.' }
    }
    if (!['image', 'audio', 'video'].includes(media.media_type) || Number(media.size_bytes) < 0) {
      return { status: 400, error: 'Invalid media_type or size_bytes.' }
    }
    const mediaId = `med_${Date.now()}_${Math.floor(Math.random() * 1000000)}`
    atomhouse.insert('media', {
      media_id: mediaId,
      user_id: userId,
      device_id: media.device_id || `mobile_${userId}`,
      observation_id: null,
      capture_id: String(media.capture_id),
      object_key: String(media.object_key),
      media_type: media.media_type,
      content_type: String(media.content_type),
      size_bytes: Number(media.size_bytes),
      uploaded_at: null,
      created_at: now,
    })
    return { status: 'registered', media_id: mediaId, uploaded: false }
  }

  if (action === 'create') {
    const captureId = typeof body.capture_id === 'string' ? body.capture_id.trim() : ''
    if (!captureId) return { status: 400, error: 'capture_id is required.' }

    const existing = rows(`SELECT * FROM observations WHERE user_id = '${esc(userId)}' AND capture_id = '${esc(captureId)}' LIMIT 1`)[0]
    if (existing) return { observation_id: existing.observation_id, status: existing.status, idempotent: true }

    const mediaIds = Array.isArray(body.media_ids) ? body.media_ids : []
    const attachedMedia = []
    for (const mediaId of mediaIds) {
      const media = rows(`SELECT media_id FROM media WHERE user_id = '${esc(userId)}' AND capture_id = '${esc(captureId)}' AND media_id = '${esc(mediaId)}' LIMIT 1`)[0]
      if (!media) return { status: 404, error: `Media ${mediaId} not found for this capture.` }
      attachedMedia.push(mediaId)
    }

    const deviceId = body.device_id || `mobile_${userId}`
    const knownDevice = rows(`SELECT device_id FROM devices WHERE device_id = '${esc(deviceId)}' AND owner_user_id = '${esc(userId)}' LIMIT 1`)[0]
    if (!knownDevice) {
      atomhouse.insert('devices', {
        device_id: String(deviceId), owner_user_id: userId, device_type: 'camera', status: 'active',
        last_seen_at: now, created_at: now,
      })
    } else {
      atomhouse.update('devices', { device_id: String(deviceId) }, { last_seen_at: now, status: 'active' })
    }

    const observationId = `obs_${Date.now()}_${Math.floor(Math.random() * 1000000)}`
    const observation = {
      observation_id: observationId,
      user_id: userId,
      device_id: String(deviceId),
      capture_id: captureId,
      status: 'awaiting_user',
      captured_at: body.captured_at || now,
      location: body.location || null,
      species_id: 'bird_001',
      common_name: '白头鹎',
      scientific_name: 'Pycnonotus sinensis',
      confidence: 0.92,
      visible_evidence: ['演示候选：头部浅色区域'],
      summary: '这是模拟识别结果，不代表真实照片识别。白头鹎常在树枝间活动。',
      prompt: { text: '这次发现可能是白头鹎。你想把它带回花园吗？', choices: ['add_to_garden', 'later', 'ignore'] },
      recognizer_provider: 'mock',
      agent_state: { step: 'awaiting_user', simulated: true },
      error_message: null,
      created_at: now,
      updated_at: now,
    }
    atomhouse.insert('observations', observation)

    for (const mediaId of attachedMedia) {
      atomhouse.update('media', { media_id: mediaId }, { observation_id: observationId })
    }
    addMessage(observationId, 'system', '收到一个新发现。当前使用模拟识别结果。')
    addMessage(observationId, 'agent', observation.summary)
    return { observation_id: observationId, status: observation.status, simulated: true }
  }

  if (action === 'decision') {
    const observationId = body.observation_id
    const decision = body.action_value
    if (!observationId || !['add_to_garden', 'later', 'ignore'].includes(decision)) {
      return { status: 400, error: 'observation_id and action_value (add_to_garden, later, ignore) are required.' }
    }
    const observation = rows(`SELECT * FROM observations WHERE user_id = '${esc(userId)}' AND observation_id = '${esc(observationId)}' LIMIT 1`)[0]
    if (!observation) return { status: 404, error: 'Observation not found.' }
    if (observation.status === 'added_to_garden' && decision === 'add_to_garden') {
      const entry = rows(`SELECT garden_entry_id FROM garden_entries WHERE user_id = '${esc(userId)}' AND species_id = '${esc(observation.species_id)}' LIMIT 1`)[0]
      return { observation_id: observationId, garden_entry_id: entry ? entry.garden_entry_id : null, status: observation.status, idempotent: true }
    }
    if (!['awaiting_user', 'deferred'].includes(observation.status)) return { status: 409, error: `Observation cannot accept a decision in state ${observation.status}.` }

    if (decision === 'later') {
      atomhouse.update('observations', { observation_id: observationId }, { status: 'deferred', updated_at: now })
      addMessage(observationId, 'child', '稍后再看')
      return { observation_id: observationId, status: 'deferred' }
    }
    if (decision === 'ignore') {
      atomhouse.update('observations', { observation_id: observationId }, { status: 'dismissed', updated_at: now })
      addMessage(observationId, 'child', '忽略这次发现')
      return { observation_id: observationId, status: 'dismissed' }
    }
    if (!observation.species_id || !observation.common_name) return { status: 409, error: 'Observation has no species candidate.' }

    const existingEntry = rows(`SELECT * FROM garden_entries WHERE user_id = '${esc(userId)}' AND species_id = '${esc(observation.species_id)}' LIMIT 1`)[0]
    let gardenEntryId
    if (existingEntry) {
      gardenEntryId = existingEntry.garden_entry_id
      atomhouse.update('garden_entries', { garden_entry_id: gardenEntryId }, {
        observation_count: Number(existingEntry.observation_count) + 1,
        last_observed_at: now,
      })
    } else {
      gardenEntryId = `garden_${Date.now()}_${Math.floor(Math.random() * 1000000)}`
      atomhouse.insert('garden_entries', {
        garden_entry_id: gardenEntryId,
        user_id: userId,
        species_id: observation.species_id,
        common_name: observation.common_name,
        scientific_name: observation.scientific_name,
        zone_id: body.zone_id || 'forest',
        x: Number.isFinite(Number(body.x)) ? Number(body.x) : 0.5,
        y: Number.isFinite(Number(body.y)) ? Number(body.y) : 0.5,
        first_observation_id: observationId,
        observation_count: 1,
        added_at: now,
        last_observed_at: now,
      })
    }
    atomhouse.update('observations', { observation_id: observationId }, { status: 'added_to_garden', updated_at: now })
    addMessage(observationId, 'child', '确认带它回花园')
    return { observation_id: observationId, garden_entry_id: gardenEntryId, status: 'added_to_garden' }
  }

  return {
    status: 400,
    error: 'action must be one of create, list, get, decision, garden, message, or media_register.',
  }
}
