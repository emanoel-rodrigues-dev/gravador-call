import React, { useState } from 'react';
import { Box, Flex, SimpleGrid, Text, chakra } from '@chakra-ui/react';
import { PlugAvatar } from '../components/PlugAvatar';

export function ContactsSettingsView({ contacts, settingsData, onRefreshContacts, onRefreshSettings }) {
  const [newName, setNewName] = useState('');
  const [newRole, setNewRole] = useState('Equipe');
  const [newColor, setNewColor] = useState('#38bdf8');
  const [newPhoto, setNewPhoto] = useState(null);
  const [creating, setCreating] = useState(false);

  const [geminiKey, setGeminiKey] = useState('');
  const [openaiKey, setOpenaiKey] = useState('');
  const [groqKey, setGroqKey] = useState('');
  const [userNameInput, setUserNameInput] = useState('');
  const [savedMsg, setSavedMsg] = useState('');
  const [aiBusyId, setAiBusyId] = useState(null);
  const [aiMsg, setAiMsg] = useState('');
  const [aiError, setAiError] = useState('');
  const [confirmDelContact, setConfirmDelContact] = useState(null);
  const [playingVoiceId, setPlayingVoiceId] = useState(null);
  const voiceAudioRef = React.useRef(null);

  const settings = settingsData?.settings || {};
  const models = settingsData?.models || [];
  const byok = settingsData?.byok || {};
  const hasAnyByokKey = Boolean(byok.has_gemini_key || byok.has_openai_key);

  React.useEffect(() => {
    if (settings.user_name) setUserNameInput(settings.user_name);
  }, [settings.user_name]);

  const togglePlayVoice = (c) => {
    if (!c.voice_url) return;
    if (voiceAudioRef.current) {
      voiceAudioRef.current.pause();
      voiceAudioRef.current = null;
    }
    if (playingVoiceId === c.id) {
      setPlayingVoiceId(null);
      return;
    }
    const a = new Audio(c.voice_url);
    voiceAudioRef.current = a;
    setPlayingVoiceId(c.id);
    a.onended = () => setPlayingVoiceId(null);
    a.onerror = () => setPlayingVoiceId(null);
    a.play().catch(() => setPlayingVoiceId(null));
  };

  const handleDeleteContact = async (contactId) => {
    const res = await fetch(`/api/contacts/${encodeURIComponent(contactId)}`, { method: 'DELETE' });
    if (res.ok) {
      setConfirmDelContact(null);
      onRefreshContacts();
    }
  };

  const handleGenerateAvatarAI = async (contactId, file) => {
    if (!file) return;
    setAiBusyId(contactId);
    setAiMsg('');
    setAiError('');
    try {
      const fd = new FormData();
      fd.append('style', 'sticker');
      fd.append('provider', 'auto');
      fd.append('file', file);
      const res = await fetch(`/api/contacts/${encodeURIComponent(contactId)}/generate-avatar`, {
        method: 'POST',
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        setAiError(data.detail || 'Erro ao gerar avatar via IA.');
      } else {
        setAiMsg(`Avatar Sticker Pop-Art (Calado + Falando) gerado via ${data.generated?.provider}!`);
        onRefreshContacts();
        setTimeout(() => setAiMsg(''), 5000);
      }
    } catch {
      setAiError('Falha de rede ao gerar avatar.');
    } finally {
      setAiBusyId(null);
    }
  };

  const handleCreateContact = async (e) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setCreating(true);
    try {
      const fd = new FormData();
      fd.append('name', newName.trim());
      fd.append('role', newRole.trim() || 'Participante');
      fd.append('color', newColor);
      if (newPhoto) fd.append('avatar', newPhoto);
      await fetch('/api/contacts', { method: 'POST', body: fd });
      setNewName('');
      setNewPhoto(null);
      onRefreshContacts();
    } finally {
      setCreating(false);
    }
  };

  const handleUploadSlot = async (contactId, slot, file) => {
    if (!file) return;
    const fd = new FormData();
    fd.append('slot', slot);
    fd.append('file', file);
    await fetch(`/api/contacts/${encodeURIComponent(contactId)}/avatar`, {
      method: 'POST',
      body: fd,
    });
    onRefreshContacts();
  };

  const handleUpdateSettings = async (patch) => {
    await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    setSavedMsg('Configurações salvas localmente!');
    setTimeout(() => setSavedMsg(''), 2200);
    onRefreshSettings();
    if (patch.user_name) onRefreshContacts();
  };

  const handleSaveUserName = async (e) => {
    e.preventDefault();
    if (!userNameInput.trim()) return;
    await handleUpdateSettings({ user_name: userNameInput.trim() });
  };

  const handleSaveByok = async (e) => {
    e.preventDefault();
    const patch = {};
    if (geminiKey.trim()) patch.gemini_api_key = geminiKey.trim();
    if (openaiKey.trim()) patch.openai_api_key = openaiKey.trim();
    if (groqKey.trim()) patch.groq_api_key = groqKey.trim();
    if (Object.keys(patch).length === 0) return;
    await handleUpdateSettings(patch);
    setGeminiKey('');
    setOpenaiKey('');
    setGroqKey('');
  };

  return (
    <Flex direction="column" gap="6">
      {/* Contacts & Plug-and-Play Avatars */}
      <Box bg="#0c141a" border="1px solid #1c2c38" borderRadius="18px" p="5">
        <Text fontSize="16px" fontWeight="800" color="#f2f7fb" mb="1">
          👥 Banco de Vozes & Avatares (Plug-and-Play)
        </Text>
        <Text fontSize="12.5px" color="#8097ac" mb="4">
          Conectado à sua pasta <code>vozes/</code>. Envie qualquer foto ou par de imagens (<code>Calado</code> / <code>Falando</code>), ou use <code>✨ Gerar IA</code> com sua chave BYOK para criar um Sticker Pop-Art animado automaticamente.
        </Text>

        {aiMsg && (
          <Text mb="3" fontSize="12px" color="phosphor" fontWeight="700">✓ {aiMsg}</Text>
        )}
        {aiError && (
          <Text mb="3" fontSize="12px" color="#f87171" fontWeight="600">⚠️ {aiError}</Text>
        )}

        <SimpleGrid columns={{ base: 1, md: 2, xl: 3 }} gap="3.5" mb="5">
          {contacts.map((c) => (
            <Flex
              key={c.id}
              direction="column"
              gap="3"
              p="3.5"
              borderRadius="14px"
              bg="#0f1820"
              border="1px solid #1b2b38"
            >
              <Flex align="center" gap="3">
                <PlugAvatar contact={c} level={0} size={56} rounded="16px" />
                <Box flex="1" minW="0">
                  <Flex align="center" justify="space-between" gap="1">
                    <Text fontSize="14px" fontWeight="700" color="#edf4fa" noOfLines={1}>
                      {c.name}
                    </Text>
                    {!c.is_self && c.id !== 'equipe' && (
                      confirmDelContact === c.id ? (
                        <Flex gap="1" flexShrink="0">
                          <chakra.button
                            type="button"
                            onClick={() => handleDeleteContact(c.id)}
                            px="1.5"
                            py="0.5"
                            borderRadius="5px"
                            fontSize="9.5px"
                            fontWeight="800"
                            bg="#ef4444"
                            color="#fff"
                            border="none"
                            cursor="pointer"
                          >
                            Sim
                          </chakra.button>
                          <chakra.button
                            type="button"
                            onClick={() => setConfirmDelContact(null)}
                            px="1.5"
                            py="0.5"
                            borderRadius="5px"
                            fontSize="9.5px"
                            bg="#182734"
                            color="#9ab1c7"
                            border="none"
                            cursor="pointer"
                          >
                            Não
                          </chakra.button>
                        </Flex>
                      ) : (
                        <chakra.button
                          type="button"
                          title="Excluir contato"
                          onClick={() => setConfirmDelContact(c.id)}
                          px="1"
                          bg="transparent"
                          border="none"
                          color="#5f768c"
                          _hover={{ color: '#f87171' }}
                          cursor="pointer"
                          fontSize="11px"
                        >
                          🗑️
                        </chakra.button>
                      )
                    )}
                  </Flex>
                  <Text fontSize="11.5px" color="#7890a6">{c.role}</Text>
                  <Flex gap="1.5" mt="1" flexWrap="wrap">
                    {c.has_voice_sample && (
                      <chakra.button
                        type="button"
                        onClick={() => togglePlayVoice(c)}
                        px="1.5"
                        py="0.5"
                        borderRadius="4px"
                        bg={playingVoiceId === c.id ? 'phosphor' : 'rgba(165, 255, 91, 0.12)'}
                        color={playingVoiceId === c.id ? '#071a0e' : 'phosphor'}
                        border="none"
                        cursor="pointer"
                        fontSize="9.5px"
                        fontWeight="700"
                      >
                        {playingVoiceId === c.id ? '⏹️ Parar voz' : '▶️ Ouvir voz'}
                      </chakra.button>
                    )}
                    {c.avatar?.idle && (
                      <Box px="1.5" py="0.5" borderRadius="4px" bg="rgba(56, 189, 248, 0.14)" color="#7dd3fc" fontSize="9.5px" fontWeight="700">
                        🖼️ {c.avatar?.wide ? 'Animado' : 'Foto'}
                      </Box>
                    )}
                  </Flex>
                </Box>
              </Flex>

              <Flex gap="1.5">
                <chakra.label
                  flex="1"
                  textAlign="center"
                  py="1.5"
                  px="2"
                  borderRadius="8px"
                  bg="#13212c"
                  border="1px solid #223545"
                  color="#bfd4e6"
                  fontSize="11px"
                  fontWeight="600"
                  cursor="pointer"
                >
                  📷 Foto / Calado
                  <input
                    type="file"
                    accept="image/*"
                    style={{ display: 'none' }}
                    onChange={(e) => handleUploadSlot(c.id, 'idle', e.target.files?.[0])}
                  />
                </chakra.label>
                <chakra.label
                  flex="1"
                  textAlign="center"
                  py="1.5"
                  px="2"
                  borderRadius="8px"
                  bg="#13212c"
                  border="1px solid #223545"
                  color="#bfd4e6"
                  fontSize="11px"
                  fontWeight="600"
                  cursor="pointer"
                >
                  🗣️ Falando
                  <input
                    type="file"
                    accept="image/*"
                    style={{ display: 'none' }}
                    onChange={(e) => handleUploadSlot(c.id, 'wide', e.target.files?.[0])}
                  />
                </chakra.label>
                <chakra.label
                  flex="1"
                  textAlign="center"
                  py="1.5"
                  px="2"
                  borderRadius="8px"
                  bg={hasAnyByokKey ? 'rgba(192, 132, 252, 0.14)' : '#101922'}
                  border="1px solid"
                  borderColor={hasAnyByokKey ? 'rgba(192, 132, 252, 0.45)' : '#1e2c38'}
                  color={hasAnyByokKey ? '#d8b4fe' : '#5e748a'}
                  fontSize="11px"
                  fontWeight="700"
                  cursor={aiBusyId ? 'wait' : 'pointer'}
                  title={hasAnyByokKey ? 'Envie uma foto real para gerar Sticker Pop-Art animado via sua chave BYOK' : 'Configure uma chave Gemini ou OpenAI abaixo para habilitar'}
                >
                  {aiBusyId === c.id ? '⏳ Gerando...' : '✨ Gerar IA'}
                  <input
                    type="file"
                    accept="image/*"
                    disabled={Boolean(aiBusyId)}
                    style={{ display: 'none' }}
                    onChange={(e) => handleGenerateAvatarAI(c.id, e.target.files?.[0])}
                  />
                </chakra.label>
              </Flex>
            </Flex>
          ))}
        </SimpleGrid>

        {/* Add New Contact Form */}
        <Box as="form" onSubmit={handleCreateContact} bg="#091016" p="4" borderRadius="14px" border="1px solid #192835">
          <Text fontSize="12px" fontWeight="700" color="phosphor" mb="2.5" fontFamily="ui-monospace, monospace">
            + CADASTRAR NOVA PESSOA
          </Text>
          <Flex gap="2.5" flexWrap="wrap" align="center">
            <chakra.input
              required
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Nome (ex: Amanda)"
              px="3"
              py="2"
              borderRadius="9px"
              bg="#0f1820"
              color="#eef5fb"
              border="1px solid #223545"
              fontSize="12.5px"
              flex="1"
              minW="160px"
            />
            <chakra.input
              value={newRole}
              onChange={(e) => setNewRole(e.target.value)}
              placeholder="Papel (ex: UX / Cliente)"
              px="3"
              py="2"
              borderRadius="9px"
              bg="#0f1820"
              color="#eef5fb"
              border="1px solid #223545"
              fontSize="12.5px"
              flex="1"
              minW="150px"
            />
            <chakra.input
              type="color"
              value={newColor}
              onChange={(e) => setNewColor(e.target.value)}
              w="40px"
              h="36px"
              p="1"
              borderRadius="8px"
              bg="#0f1820"
              border="1px solid #223545"
              cursor="pointer"
            />
            <chakra.label
              px="3"
              py="2"
              borderRadius="9px"
              bg="#12202b"
              border="1px solid #223545"
              color="#b5cbe0"
              fontSize="12px"
              cursor="pointer"
            >
              {newPhoto ? `✓ ${newPhoto.name.slice(0, 14)}` : '📷 Anexar Foto'}
              <input type="file" accept="image/*" style={{ display: 'none' }} onChange={(e) => setNewPhoto(e.target.files?.[0] || null)} />
            </chakra.label>
            <chakra.button
              type="submit"
              disabled={creating}
              px="4"
              py="2"
              borderRadius="9px"
              fontSize="12.5px"
              fontWeight="800"
              bg="phosphor"
              color="#071a0e"
              border="none"
              cursor="pointer"
            >
              {creating ? 'Salvando...' : 'Adicionar'}
            </chakra.button>
          </Flex>
        </Box>
      </Box>

      {/* Whisper Local Model Settings + Open Source BYOK */}
      <SimpleGrid columns={{ base: 1, lg: 2 }} gap="5">
        {/* Local Transcription Engine */}
        <Box bg="#0c141a" border="1px solid #1c2c38" borderRadius="18px" p="5">
          <Text fontSize="15.5px" fontWeight="800" color="#f2f7fb" mb="1">
            ⚡ Motor Local de Transcrição (0 Tokens)
          </Text>
          <Text fontSize="12px" color="#8097ac" mb="4">
            Roda 100% na GPU Metal do seu Mac via Apple MLX.
          </Text>

          <Flex direction="column" gap="2.5" mb="4">
            {models.map((m) => {
              const active = settings.model === m.id;
              return (
                <chakra.button
                  key={m.id}
                  type="button"
                  textAlign="left"
                  onClick={() => handleUpdateSettings({ model: m.id })}
                  p="3.5"
                  borderRadius="12px"
                  cursor="pointer"
                  bg={active ? 'rgba(165, 255, 91, 0.1)' : '#0f1820'}
                  border="1px solid"
                  borderColor={active ? 'phosphor' : '#1b2c3a'}
                >
                  <Flex justify="space-between" align="center" gap="2" mb="1">
                    <Text fontSize="13px" fontWeight="700" color={active ? 'phosphor' : '#e6eef5'}>
                      {m.name}
                    </Text>
                    <Text fontSize="10px" fontWeight="700" color="#9ab1c7" bg="#14222d" px="2" py="0.5" borderRadius="6px">
                      {m.tag}
                    </Text>
                  </Flex>
                  <Text fontSize="11.5px" color="#8097ac" lineHeight="1.45">
                    {m.desc}
                  </Text>
                </chakra.button>
              );
            })}
          </Flex>

          <Box as="form" onSubmit={handleSaveUserName} bg="#091016" p="3" borderRadius="11px" border="1px solid #182734" mb="3">
            <Text fontSize="11px" fontWeight="700" color="#8aa2b8" mb="1.5">
              SEU NOME NAS TRANSCRIÇÕES (MICROFONE LOCAL)
            </Text>
            <Flex gap="2">
              <chakra.input
                value={userNameInput}
                onChange={(e) => setUserNameInput(e.target.value)}
                placeholder="Ex: Seu Nome"
                flex="1"
                px="3"
                py="1.5"
                borderRadius="8px"
                bg="#0f1820"
                color="#eef5fb"
                border="1px solid #223545"
                fontSize="12.5px"
              />
              <chakra.button
                type="submit"
                px="3.5"
                py="1.5"
                borderRadius="8px"
                fontSize="12px"
                fontWeight="800"
                bg="phosphor"
                color="#071a0e"
                border="none"
                cursor="pointer"
              >
                Salvar
              </chakra.button>
            </Flex>
          </Box>

          <Flex align="center" justify="space-between" bg="#091016" p="3" borderRadius="11px" border="1px solid #182734">
            <Text fontSize="12.5px" color="#d2e0ed" fontWeight="600">
              Transcrever automaticamente ao clicar em Parar
            </Text>
            <chakra.button
              type="button"
              onClick={() => handleUpdateSettings({ auto_transcribe: !settings.auto_transcribe })}
              px="3"
              py="1"
              borderRadius="999px"
              fontSize="11.5px"
              fontWeight="800"
              cursor="pointer"
              bg={settings.auto_transcribe ? 'phosphor' : '#1b2a36'}
              color={settings.auto_transcribe ? '#071a0e' : '#8097ac'}
              border="none"
            >
              {settings.auto_transcribe ? 'ATIVADO' : 'MANUAL'}
            </chakra.button>
          </Flex>
        </Box>

        {/* Open Source Safe BYOK Section */}
        <Box bg="#0c141a" border="1px solid #1c2c38" borderRadius="18px" p="5">
          <Text fontSize="15.5px" fontWeight="800" color="#f2f7fb" mb="1">
            🔐 Chaves BYOK Opcionais (Seguro p/ Open Source)
          </Text>
          <Text fontSize="12px" color="#8097ac" mb="4" lineHeight="1.5">
            O app funciona <b>100% de graça sem nenhuma chave</b>. Caso o usuário queira gerar personagens estilizados via nuvem no cadastro de contatos, cada um coloca sua própria chave — salva apenas no <code>.env</code> local (bloqueado no <code>.gitignore</code>).
          </Text>

          <Box as="form" onSubmit={handleSaveByok}>
            <Flex direction="column" gap="3">
              <Box>
                <Flex justify="space-between" mb="1" fontSize="11.5px">
                  <Text fontWeight="700" color="#b8cde0">Groq API Key (Whisper Nuvem • 0% GPU do Mac)</Text>
                  <Text color={byok.has_groq_key ? 'emerald' : '#6c849b'} fontWeight="700">
                    {byok.has_groq_key ? '✓ Configurada no .env' : 'Opcional (Plano grátis)'}
                  </Text>
                </Flex>
                <chakra.input
                  type="password"
                  value={groqKey}
                  onChange={(e) => setGroqKey(e.target.value)}
                  placeholder="gsk_... (opcional — transcreve em ~3s na nuvem)"
                  w="100%"
                  px="3"
                  py="2"
                  borderRadius="9px"
                  bg="#0f1820"
                  color="#eef5fb"
                  border="1px solid #223545"
                  fontSize="12.5px"
                />
              </Box>

              <Box>
                <Flex justify="space-between" mb="1" fontSize="11.5px">
                  <Text fontWeight="700" color="#b8cde0">Gemini API Key (Nano Banana — Avatares)</Text>
                  <Text color={byok.has_gemini_key ? 'emerald' : '#6c849b'} fontWeight="700">
                    {byok.has_gemini_key ? '✓ Configurada no .env' : 'Opcional'}
                  </Text>
                </Flex>
                <chakra.input
                  type="password"
                  value={geminiKey}
                  onChange={(e) => setGeminiKey(e.target.value)}
                  placeholder="AIza... ou AQ... (opcional)"
                  w="100%"
                  px="3"
                  py="2"
                  borderRadius="9px"
                  bg="#0f1820"
                  color="#eef5fb"
                  border="1px solid #223545"
                  fontSize="12.5px"
                />
              </Box>

              <Box>
                <Flex justify="space-between" mb="1" fontSize="11.5px">
                  <Text fontWeight="700" color="#b8cde0">OpenAI API Key (gpt-image-1)</Text>
                  <Text color={byok.has_openai_key ? 'emerald' : '#6c849b'} fontWeight="700">
                    {byok.has_openai_key ? '✓ Configurada no .env' : 'Opcional'}
                  </Text>
                </Flex>
                <chakra.input
                  type="password"
                  value={openaiKey}
                  onChange={(e) => setOpenaiKey(e.target.value)}
                  placeholder="sk-proj-... (opcional)"
                  w="100%"
                  px="3"
                  py="2"
                  borderRadius="9px"
                  bg="#0f1820"
                  color="#eef5fb"
                  border="1px solid #223545"
                  fontSize="12.5px"
                />
              </Box>

              <chakra.button
                type="submit"
                alignSelf="flex-start"
                px="4"
                py="2"
                borderRadius="9px"
                fontSize="12px"
                fontWeight="700"
                bg="#152532"
                color="#dbe9f6"
                border="1px solid #263d4f"
                cursor="pointer"
                _hover={{ borderColor: 'phosphor', color: 'phosphor' }}
              >
                Salvar Chaves no .env Local
              </chakra.button>
            </Flex>
          </Box>

          {savedMsg && (
            <Text mt="3" fontSize="12px" color="phosphor" fontWeight="700">
              ✓ {savedMsg}
            </Text>
          )}
        </Box>
      </SimpleGrid>
    </Flex>
  );
}
