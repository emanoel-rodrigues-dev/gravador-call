import React, { useEffect, useRef, useState } from 'react';
import { Box, Flex, SimpleGrid, Text, chakra } from '@chakra-ui/react';
import { PlugAvatar } from '../components/PlugAvatar';
import { SceneBar } from '../components/SceneBar';
import { createEchoGuard } from '../echoGuard';

export function LiveStudioView({
  live,
  contacts,
  settings,
  scenes = [],
  activeScene,
  onSelectScene,
  onUploadScene,
  onRefreshSessions,
  onOpenSession,
  onRefreshContacts,
}) {
  const [mode, setMode] = useState(settings?.mode || 'reuniao');
  const [language, setLanguage] = useState(settings?.language || 'pt');
  const [multiSpeaker, setMultiSpeaker] = useState(true);
  const [selectedIds, setSelectedIds] = useState([]); // vazio = auto-detectar todos do Banco de Vozes
  const [singleId, setSingleId] = useState('');
  const [busy, setBusy] = useState(false);
  const [simulating, setSimulating] = useState(false);
  const [simLevels, setSimLevels] = useState({ mic: 0, sys: 0 });
  const [feedback, setFeedback] = useState('');
  const [projects, setProjects] = useState([]);
  const [projeto, setProjeto] = useState('');
  const [echo, setEcho] = useState({ echo: false, sustained: false });
  const echoGuardRef = useRef(null);
  const [mics, setMics] = useState(null);
  const [newPersonOpen, setNewPersonOpen] = useState(false);
  const [newPersonName, setNewPersonName] = useState('');
  const [newPersonBusy, setNewPersonBusy] = useState(false);
  const [newPersonMsg, setNewPersonMsg] = useState('');
  const newPersonRef = useRef(null);

  useEffect(() => {
    fetch('/api/projects')
      .then((r) => r.json())
      .then((d) => setProjects(d.projects || []))
      .catch(() => setProjects([]));
  }, []);

  useEffect(() => {
    let ativo = true;
    const ler = () =>
      fetch('/api/mic')
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => ativo && setMics(d))
        .catch(() => ativo && setMics(null));
    ler();
    const id = setInterval(ler, 3000);
    return () => {
      ativo = false;
      clearInterval(id);
    };
  }, [live.recording]);

  const selfContact = contacts.find((c) => c.is_self) || { id: 'me', name: 'Você', initials: 'VC', color: '#a5ff5b', avatar: {} };
  const participants = contacts.filter((c) => !c.is_self && c.id !== 'equipe');
  const singleContact = participants.find((c) => c.id === singleId) || participants[0] || {
    id: 'participante',
    name: 'Participante',
    role: 'Call',
    initials: 'PA',
    color: '#c084fc',
    avatar: {},
  };

  const toggleMember = (cid) => {
    setSelectedIds((prev) => (prev.includes(cid) ? prev.filter((x) => x !== cid) : [...prev, cid]));
  };

  const handleCreatePerson = async (e) => {
    e.preventDefault();
    const name = newPersonName.trim();
    if (!name || newPersonBusy) return;
    setNewPersonBusy(true);
    setNewPersonMsg('');
    try {
      const palette = ['#38bdf8', '#fb923c', '#c084fc', '#f472b6', '#facc15', '#34d399'];
      const fd = new FormData();
      fd.append('name', name);
      fd.append('role', 'Participante');
      fd.append('color', palette[participants.length % palette.length]);
      const res = await fetch('/api/contacts', { method: 'POST', body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.contact) {
        setNewPersonMsg('Não consegui cadastrar agora.');
        return;
      }
      if (!live.recording && selectedIds.length > 0) {
        setSelectedIds((prev) => [...prev, data.contact.id]);
      }
      if (onRefreshContacts) await onRefreshContacts();
      setNewPersonName('');
      setNewPersonOpen(false);
      setNewPersonMsg(
        live.recording
          ? `${data.contact.name} cadastrado. Depois da call, renomeie "Pessoa N" para esse nome e a voz fica salva.`
          : `${data.contact.name} cadastrado.`
      );
      setTimeout(() => setNewPersonMsg(''), 9000);
    } catch {
      setNewPersonMsg('Erro ao conectar com o gravador local.');
    } finally {
      setNewPersonBusy(false);
    }
  };

  const openNewPerson = () => {
    setNewPersonOpen(true);
    setTimeout(() => newPersonRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50);
  };

  const handleSelectSingle = (cid) => {
    setSingleId(cid);
    const chosen = participants.find((p) => p.id === cid);
    if (chosen && /ingl[eê]s|english|teacher/i.test(`${chosen.name} ${chosen.role || ''}`)) {
      setMode('ingles');
      setLanguage('auto');
    }
  };

  useEffect(() => {
    if (!simulating || live.recording) {
      setSimLevels({ mic: 0, sys: 0 });
      return;
    }
    let raf;
    const t0 = performance.now();
    let last = 0;
    const tick = (now) => {
      if (now - last >= 45) {
        last = now;
        const t = (now - t0) / 1000;
        const turn = t % 6.0;
        if (turn < 3.0) {
          const amp = Math.max(0, 0.42 + 0.45 * Math.sin(t * 14) * Math.sin(t * 3.1));
          setSimLevels({ mic: amp, sys: 0.02 });
        } else {
          const amp = Math.max(0, 0.42 + 0.45 * Math.sin(t * 13 + 1.2) * Math.sin(t * 2.8));
          setSimLevels({ mic: 0.02, sys: amp });
        }
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [simulating, live.recording]);

  useEffect(() => {
    if (!live.recording) {
      echoGuardRef.current = null;
      setEcho((prev) => (prev.echo || prev.sustained ? { echo: false, sustained: false } : prev));
      return;
    }
    if (!echoGuardRef.current) echoGuardRef.current = createEchoGuard();
    const next = echoGuardRef.current(live.mic, live.sys);
    setEcho((prev) => (prev.echo === next.echo && prev.sustained === next.sustained ? prev : next));
  }, [live]);

  const effectiveMic = live.recording ? (echo.echo ? 0 : live.mic) : simLevels.mic;
  const effectiveSys = live.recording ? live.sys : simLevels.sys;

  const selectedGroupContacts = selectedIds.length > 0
    ? participants.filter((p) => selectedIds.includes(p.id))
    : participants.slice(0, 4);

  const handleStart = async () => {
    setBusy(true);
    setFeedback('');
    try {
      const partLabel = multiSpeaker
        ? (selectedIds.length > 0
            ? selectedGroupContacts.map((c) => c.name).join(', ')
            : 'Grupo (Auto-Detectar Vozes)')
        : singleContact.name;

      const res = await fetch('/api/record/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          mode,
          language,
          multi_speaker: multiSpeaker,
          participant_ids: multiSpeaker ? selectedIds : [singleContact.id],
          participant_id: multiSpeaker ? 'equipe' : singleContact.id,
          participant_name: partLabel,
          projeto: projeto || null,
        }),
      });
      const data = await res.json();
      if (!data.ok) setFeedback(data.message || 'Não foi possível iniciar.');
    } catch {
      setFeedback('Erro ao conectar com o gravador local.');
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    setBusy(true);
    setFeedback('');
    try {
      const res = await fetch('/api/record/stop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ auto_transcribe: settings?.auto_transcribe ?? true }),
      });
      const data = await res.json();
      if (data.ok) {
        setFeedback(
          data.auto_transcribe_started
            ? `Gravação salva (${data.session}) — Whisper + Biometria de Vozes iniciados (0 tokens)!`
            : `Gravação salva em ${data.session}!`
        );
        onRefreshSessions();
      } else {
        setFeedback(data.message || 'Não foi possível finalizar a gravação.');
      }
    } catch {
      setFeedback('Erro ao finalizar gravação.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Flex direction="column" gap="5">
      {/* Control Deck */}
      <Box bg="#0c141a" border="1px solid #1c2c38" borderRadius="18px" p="5">
        <Flex justify="space-between" align={{ base: 'flex-start', md: 'center' }} direction={{ base: 'column', md: 'row' }} gap="4">
          <Box>
            <Flex align="center" gap="2.5" mb="1">
              {live.recording ? (
                <Flex align="center" gap="2" px="2.5" py="1" borderRadius="999px" bg="rgba(239, 68, 68, 0.16)" border="1px solid rgba(239, 68, 68, 0.5)">
                  <Box className="rec-dot" w="8px" h="8px" borderRadius="50%" bg="#ef4444" />
                  <Text fontSize="11px" fontWeight="800" color="#fca5a5" fontFamily="ui-monospace, monospace">
                    GRAVANDO • {live.elapsed_fmt}
                  </Text>
                </Flex>
              ) : (
                <Flex align="center" gap="2" px="2.5" py="1" borderRadius="999px" bg="rgba(165, 255, 91, 0.1)" border="1px solid rgba(165, 255, 91, 0.32)">
                  <Box w="7px" h="7px" borderRadius="50%" bg="phosphor" />
                  <Text fontSize="11px" fontWeight="700" color="phosphor" fontFamily="ui-monospace, monospace">
                    PRONTO • BIOMETRIA MULTI-VOZES ATIVA (27 MB)
                  </Text>
                </Flex>
              )}
            </Flex>
            <Text fontSize="20px" fontWeight="800" color="#f2f7fb" mt="1">
              {live.recording ? `Capturando: ${live.active_participant}` : 'Estúdio de Gravação & Transcrição Local'}
            </Text>
            <Text fontSize="12.5px" color="#8097ac" mt="0.5">
              Suporta <b>call 1-a-1</b> ou <b>reuniões com várias pessoas</b> — identifica vozes cadastradas + separa novas como Pessoa 1, Pessoa 2...
            </Text>
          </Box>

          <Flex gap="2.5" align="center" flexShrink="0">
            {!live.recording ? (
              <chakra.button
                type="button"
                disabled={busy}
                onClick={handleStart}
                px="6"
                py="3.5"
                borderRadius="14px"
                fontSize="14px"
                fontWeight="800"
                cursor="pointer"
                bg="phosphor"
                color="#071a0e"
                border="none"
                boxShadow="0 8px 26px rgba(165, 255, 91, 0.25)"
                _hover={{ bg: '#bdff87' }}
                opacity={busy ? 0.6 : 1}
              >
                {busy ? 'Iniciando...' : '🔴 Iniciar Gravação'}
              </chakra.button>
            ) : (
              <chakra.button
                type="button"
                disabled={busy}
                onClick={handleStop}
                px="6"
                py="3.5"
                borderRadius="14px"
                fontSize="14px"
                fontWeight="800"
                cursor="pointer"
                bg="#ef4444"
                color="#fff"
                border="none"
                boxShadow="0 8px 26px rgba(239, 68, 68, 0.32)"
                _hover={{ bg: '#f87171' }}
                opacity={busy ? 0.6 : 1}
              >
                {busy ? 'Finalizando...' : '⏹️ Parar & Transcrever (0 tokens)'}
              </chakra.button>
            )}
          </Flex>
        </Flex>

        {/* Session Options */}
        <SimpleGrid columns={{ base: 1, md: 3 }} gap="3.5" mt="5" pt="4" borderTop="1px solid #16232e">
          {/* Tipo de Sala: Grupo vs 1-a-1 */}
          <Box>
            <Text fontSize="10.5px" fontWeight="700" color="#6d859c" mb="1.5" letterSpacing="0.06em">
              FORMATO DA CALL
            </Text>
            <Flex gap="1.5">
              <chakra.button
                type="button"
                disabled={live.recording}
                onClick={() => setMultiSpeaker(true)}
                flex="1"
                py="2"
                px="2"
                borderRadius="9px"
                fontSize="11.5px"
                fontWeight="700"
                cursor={live.recording ? 'not-allowed' : 'pointer'}
                bg={multiSpeaker ? 'rgba(165, 255, 91, 0.14)' : '#101a22'}
                color={multiSpeaker ? 'phosphor' : '#8aa1b8'}
                border="1px solid"
                borderColor={multiSpeaker ? 'phosphor' : '#1e2f3d'}
              >
                👥 Grupo (Várias Vozes)
              </chakra.button>
              <chakra.button
                type="button"
                disabled={live.recording}
                onClick={() => setMultiSpeaker(false)}
                flex="1"
                py="2"
                px="2"
                borderRadius="9px"
                fontSize="11.5px"
                fontWeight="700"
                cursor={live.recording ? 'not-allowed' : 'pointer'}
                bg={!multiSpeaker ? 'rgba(192, 132, 252, 0.16)' : '#101a22'}
                color={!multiSpeaker ? 'violet' : '#8aa1b8'}
                border="1px solid"
                borderColor={!multiSpeaker ? 'violet' : '#1e2f3d'}
              >
                👤 1-a-1 (Só 2 pessoas)
              </chakra.button>
            </Flex>
          </Box>

          {/* Mode */}
          <Box>
            <Text fontSize="10.5px" fontWeight="700" color="#6d859c" mb="1.5" letterSpacing="0.06em">
              CONTEXTO / PROMPT
            </Text>
            <Flex gap="1.5">
              {[
                { id: 'reuniao', label: '💻 Dev' },
                { id: 'ingles', label: '🇺🇸 Inglês' },
                { id: 'geral', label: '🗣️ Geral' },
              ].map((m) => (
                <chakra.button
                  key={m.id}
                  type="button"
                  disabled={live.recording}
                  onClick={() => setMode(m.id)}
                  flex="1"
                  py="2"
                  px="2"
                  borderRadius="9px"
                  fontSize="11.5px"
                  fontWeight="700"
                  cursor={live.recording ? 'not-allowed' : 'pointer'}
                  bg={mode === m.id ? 'rgba(165, 255, 91, 0.14)' : '#101a22'}
                  color={mode === m.id ? 'phosphor' : '#8aa1b8'}
                  border="1px solid"
                  borderColor={mode === m.id ? 'phosphor' : '#1e2f3d'}
                >
                  {m.label}
                </chakra.button>
              ))}
            </Flex>
          </Box>

          {/* Language */}
          <Box>
            <Text fontSize="10.5px" fontWeight="700" color="#6d859c" mb="1.5" letterSpacing="0.06em">
              IDIOMA DO WHISPER
            </Text>
            <Flex gap="1.5">
              {[
                { id: 'pt', label: 'PT-BR' },
                { id: 'auto', label: 'Auto (PT/EN)' },
                { id: 'en', label: 'Inglês' },
              ].map((l) => (
                <chakra.button
                  key={l.id}
                  type="button"
                  disabled={live.recording}
                  onClick={() => setLanguage(l.id)}
                  flex="1"
                  py="2"
                  px="2"
                  borderRadius="9px"
                  fontSize="11.5px"
                  fontWeight="700"
                  cursor={live.recording ? 'not-allowed' : 'pointer'}
                  bg={language === l.id ? 'rgba(20, 241, 149, 0.14)' : '#101a22'}
                  color={language === l.id ? 'emerald' : '#8aa1b8'}
                  border="1px solid"
                  borderColor={language === l.id ? 'emerald' : '#1e2f3d'}
                >
                  {l.label}
                </chakra.button>
              ))}
            </Flex>
          </Box>
        </SimpleGrid>

        {projects.length > 0 && (
          <Box mt="3.5" pt="3.5" borderTop="1px solid #16232e">
            <Text fontSize="10.5px" fontWeight="700" color="#6d859c" mb="2" letterSpacing="0.06em">
              PROJETO DA REUNIÃO (A ATA VAI PARA ESTA PASTA)
            </Text>
            <Flex gap="1.5" flexWrap="wrap">
              {[{ id: '', label: 'Claude decide' }, ...projects.map((p) => ({ id: p, label: p }))].map((p) => (
                <chakra.button
                  key={p.id || 'auto'}
                  type="button"
                  disabled={live.recording}
                  onClick={() => setProjeto(p.id)}
                  py="1.5"
                  px="3"
                  borderRadius="999px"
                  fontSize="11.5px"
                  fontWeight="700"
                  cursor={live.recording ? 'not-allowed' : 'pointer'}
                  bg={projeto === p.id ? 'rgba(165, 255, 91, 0.14)' : '#101a22'}
                  color={projeto === p.id ? 'phosphor' : '#8aa1b8'}
                  border="1px solid"
                  borderColor={projeto === p.id ? 'phosphor' : '#1e2f3d'}
                >
                  {p.label}
                </chakra.button>
              ))}
            </Flex>
          </Box>
        )}

        {/* Multi-select chips (Group) OR Single-person selector (1-on-1) */}
        <Box mt="3.5" pt="3.5" borderTop="1px solid #16232e">
          {multiSpeaker ? (
            <>
              <Flex justify="space-between" align="center" mb="2" flexWrap="wrap" gap="2">
                <Text fontSize="10.5px" fontWeight="700" color="#6d859c" letterSpacing="0.06em">
                  QUEM ESTÁ NA REUNIÃO? (OPCIONAL — DEIXE VAZIO PARA AUTO-DETECTAR TODOS + NOVOS)
                </Text>
                {selectedIds.length > 0 && (
                  <chakra.button
                    type="button"
                    onClick={() => setSelectedIds([])}
                    fontSize="10.5px"
                    color="#9ab1c7"
                    bg="transparent"
                    border="none"
                    cursor="pointer"
                  >
                    Limpar seleção (Auto-Detectar Todos)
                  </chakra.button>
                )}
              </Flex>
              <Flex gap="2" flexWrap="wrap">
                {participants.map((p) => {
                  const picked = selectedIds.includes(p.id);
                  return (
                    <chakra.button
                      key={p.id}
                      type="button"
                      disabled={live.recording}
                      onClick={() => toggleMember(p.id)}
                      px="3"
                      py="1.5"
                      borderRadius="999px"
                      fontSize="12px"
                      fontWeight="600"
                      cursor={live.recording ? 'not-allowed' : 'pointer'}
                      bg={picked ? `${p.color}22` : '#101a22'}
                      color={picked ? p.color : '#95acc2'}
                      border="1px solid"
                      borderColor={picked ? p.color : '#1f303e'}
                    >
                      {picked ? '✓ ' : '+ '}
                      {p.name}
                      {p.has_voice_sample ? ' 🎙️' : ''}
                    </chakra.button>
                  );
                })}
                <chakra.button
                  type="button"
                  onClick={openNewPerson}
                  px="3"
                  py="1.5"
                  borderRadius="999px"
                  fontSize="12px"
                  fontWeight="600"
                  cursor="pointer"
                  bg="#101a22"
                  color="#a5ff5b"
                  border="1px dashed"
                  borderColor="#3f6b2b"
                >
                  + Nova pessoa
                </chakra.button>
              </Flex>
              <Box ref={newPersonRef}>
                {newPersonOpen && (
                  <Flex as="form" onSubmit={handleCreatePerson} gap="2" mt="3" align="center" flexWrap="wrap">
                    <chakra.input
                      autoFocus
                      value={newPersonName}
                      onChange={(e) => setNewPersonName(e.target.value)}
                      placeholder="Nome da pessoa (ex: Amanda)"
                      px="3"
                      py="1.5"
                      borderRadius="10px"
                      fontSize="12px"
                      bg="#0b141b"
                      color="#e6f1ea"
                      border="1px solid #2a3f50"
                      minW="220px"
                    />
                    <chakra.button
                      type="submit"
                      disabled={!newPersonName.trim() || newPersonBusy}
                      px="3"
                      py="1.5"
                      borderRadius="10px"
                      fontSize="12px"
                      fontWeight="700"
                      cursor="pointer"
                      bg="#a5ff5b"
                      color="#0a140c"
                      opacity={!newPersonName.trim() || newPersonBusy ? 0.5 : 1}
                    >
                      {newPersonBusy ? 'Cadastrando...' : 'Cadastrar'}
                    </chakra.button>
                    <chakra.button
                      type="button"
                      onClick={() => {
                        setNewPersonOpen(false);
                        setNewPersonName('');
                      }}
                      fontSize="12px"
                      color="#9ab1c7"
                      bg="transparent"
                      border="none"
                      cursor="pointer"
                    >
                      Cancelar
                    </chakra.button>
                  </Flex>
                )}
                {newPersonMsg && (
                  <Text mt="2" fontSize="11.5px" color="#a5ff5b">
                    {newPersonMsg}
                  </Text>
                )}
              </Box>
            </>
          ) : (
            <Box>
              <Text fontSize="10.5px" fontWeight="700" color="#6d859c" mb="2" letterSpacing="0.06em">
                SELECIONE A PESSOA DA CALL 1-A-1:
              </Text>
              <Flex gap="2" flexWrap="wrap">
                {participants.map((p) => {
                  const picked = singleId === p.id;
                  return (
                    <chakra.button
                      key={p.id}
                      type="button"
                      disabled={live.recording}
                      onClick={() => handleSelectSingle(p.id)}
                      px="3"
                      py="1.5"
                      borderRadius="999px"
                      fontSize="12px"
                      fontWeight="700"
                      cursor={live.recording ? 'not-allowed' : 'pointer'}
                      bg={picked ? `${p.color}24` : '#101a22'}
                      color={picked ? p.color : '#95acc2'}
                      border="1px solid"
                      borderColor={picked ? p.color : '#1f303e'}
                    >
                      {p.name}
                    </chakra.button>
                  );
                })}
              </Flex>
            </Box>
          )}
        </Box>

        {feedback && <Text mt="3" fontSize="12px" color="phosphor" fontWeight="600">✓ {feedback}</Text>}
        {live.last_error && <Text mt="3" fontSize="12px" color="#f87171" fontWeight="600">⚠️ {live.last_error}</Text>}
      </Box>

      {/* Live Dual-Channel Avatar Stage with Cinematic Scene Backdrop! */}
      <Box
        position="relative"
        overflow="hidden"
        bg="console"
        border="1px solid"
        borderColor={live.recording ? 'phosphor' : 'circuit'}
        borderRadius="18px"
        p="5"
        css={
          activeScene?.url
            ? {
                '&::before': {
                  content: '""',
                  position: 'absolute',
                  inset: 0,
                  backgroundImage: `url("${activeScene.url}")`,
                  backgroundSize: 'cover',
                  backgroundPosition: 'center',
                  filter: ['magia', 'podcast', 'lofi'].includes(activeScene.id) ? 'brightness(2.1) saturate(1.5)' : activeScene.id.startsWith('meu-') ? 'none' : 'brightness(0.9)',
                },
                '&::after': {
                  content: '""',
                  position: 'absolute',
                  inset: 0,
                  background:
                    ['magia', 'podcast', 'lofi'].includes(activeScene.id)
                      ? 'linear-gradient(180deg, rgba(6, 10, 16, 0.28) 0%, rgba(6, 10, 16, 0.06) 50%, rgba(6, 10, 16, 0.38) 100%)'
                      : 'linear-gradient(180deg, rgba(6, 10, 16, 0.6) 0%, rgba(6, 10, 16, 0.08) 34%, rgba(6, 10, 16, 0.18) 100%)',
                },
                '& > *': { position: 'relative', zIndex: 1 },
              }
            : undefined
        }
      >
        <Flex justify="space-between" align="center" mb="4" flexWrap="wrap" gap="2.5">
          <Box>
            <Text fontFamily="ui-monospace, monospace" fontSize="11px" fontWeight="800" color="phosphor" letterSpacing="0.08em" textShadow="0 1px 8px rgba(0,0,0,0.8)">
              PALCO AO VIVO • {multiSpeaker ? 'SALA EM GRUPO (DIARIZAÇÃO AUTOMÁTICA)' : 'CALL 1-A-1 (HARDWARE DIRETO)'}
            </Text>
            <Text fontSize="12px" color="#b6d0be" textShadow="0 1px 6px rgba(0,0,0,0.85)">
              {multiSpeaker
                ? 'Ao parar a call, o motor biométrico CAM++ (27 MB) separa automaticamente cada voz da sala!'
                : 'Microfone = Você • Áudio do sistema = ' + singleContact.name}
            </Text>
          </Box>
          <Flex direction="column" align="flex-start" gap="2">
            <SceneBar
              scenes={scenes}
              activeSceneId={activeScene?.id}
              onSelectScene={onSelectScene}
              onUploadScene={onUploadScene}
            />
            {!live.recording && (
              <chakra.button
                type="button"
                onClick={() => setSimulating((s) => !s)}
                px="3"
                py="1"
                borderRadius="999px"
                fontSize="10.5px"
                fontWeight="700"
                cursor="pointer"
                bg={simulating ? 'rgba(165, 255, 91, 0.22)' : 'rgba(10, 18, 14, 0.78)'}
                color={simulating ? 'phosphor' : '#a7c4b0'}
                border="1px solid"
                borderColor={simulating ? 'phosphor' : 'rgba(165, 255, 91, 0.25)'}
                backdropFilter="blur(6px)"
              >
                {simulating ? '⏹️ Parar' : '🧪 Simular Fala'}
              </chakra.button>
            )}
          </Flex>
        </Flex>

        <SimpleGrid columns={{ base: 1, md: 2 }} gap="4">
          {/* Channel 1: Self (Local Mic) */}
          <Flex
            direction="column"
            align="center"
            justify="center"
            p="5"
            borderRadius="16px"
            bg={activeScene?.url ? 'rgba(8, 14, 18, 0.16)' : '#08100b'}
            backdropFilter={activeScene?.url ? 'blur(1px)' : undefined}
            textShadow={activeScene?.url ? '0 1px 4px rgba(0, 0, 0, 0.9)' : undefined}
            border="1px solid"
            borderColor={effectiveMic > 0.08 ? 'phosphor' : 'rgba(148, 163, 184, 0.22)'}
            boxShadow={effectiveMic > 0.08 ? '0 0 28px rgba(165, 255, 91, 0.22)' : '0 8px 24px rgba(0,0,0,0.35)'}
            gap="3"
          >
            <PlugAvatar contact={selfContact} level={effectiveMic} size={114} rounded="20px" showLedBars />
            <Box textAlign="center">
              <Text fontSize="15px" fontWeight="800" color={effectiveMic > 0.08 ? 'phosphor' : '#eef7f1'}>
                {selfContact.name} (Você)
              </Text>
              <Text fontSize="11px" color="#9ab8a4" fontFamily="ui-monospace, monospace">
                {effectiveMic > 0.08 ? '● MICROFONE ATIVO' : echo.echo ? '◐ ECO DA CALL' : '○ MICROFONE EM ESPERA'}
              </Text>
              {mics?.mic && (
                <Text mt="1" fontSize="11px" fontWeight="700" color="#e3f1e8" maxW="230px">
                  {live.recording ? 'Gravando do' : 'Vai gravar do'}: {mics.mic}
                </Text>
              )}
              {mics?.teams_outro_mic && (
                <Text mt="1.5" fontSize="11px" color="#facc15" maxW="240px" bg="rgba(8, 14, 18, 0.85)" px="2.5" py="1.5" borderRadius="8px">
                  O Teams está usando outro microfone ({mics.teams_outro_mic}). Escolha o mesmo nos dois, senão sua voz pode não sair.
                </Text>
              )}
              {live.recording && echo.sustained && (
                <Text mt="1" fontSize="10.5px" color="#facc15" maxW="230px">
                  O microfone está captando o som da call. Use fone para o app não confundir.
                </Text>
              )}
            </Box>
          </Flex>

          {/* Channel 2: Single Person OR Group Room */}
          <Flex
            direction="column"
            align="center"
            justify="center"
            p="5"
            borderRadius="16px"
            bg={activeScene?.url ? 'rgba(8, 14, 18, 0.16)' : '#08100b'}
            backdropFilter={activeScene?.url ? 'blur(1px)' : undefined}
            textShadow={activeScene?.url ? '0 1px 4px rgba(0, 0, 0, 0.9)' : undefined}
            border="1px solid"
            borderColor={effectiveSys > 0.08 ? '#c084fc' : 'rgba(148, 163, 184, 0.22)'}
            boxShadow={effectiveSys > 0.08 ? '0 0 28px rgba(192, 132, 252, 0.24)' : '0 8px 24px rgba(0,0,0,0.35)'}
            gap="3"
          >
            {multiSpeaker ? (
              selectedIds.length === 1 && selectedGroupContacts[0] ? (
                <>
                  <PlugAvatar contact={selectedGroupContacts[0]} level={effectiveSys} size={114} rounded="20px" showLedBars />
                  <Box textAlign="center">
                    <Text fontSize="15px" fontWeight="800" color={effectiveSys > 0.08 ? selectedGroupContacts[0].color : '#d5e6da'}>
                      {selectedGroupContacts[0].name}
                    </Text>
                    <Text fontSize="11px" color="#6c8c75" fontFamily="ui-monospace, monospace">
                      {effectiveSys > 0.08 ? '● ÁUDIO DA CALL ATIVO' : '○ ÁUDIO DA CALL EM ESPERA'}
                    </Text>
                  </Box>
                </>
              ) : (
                <>
                  <Flex gap="3.5" flexWrap="wrap" justify="center" align="center" maxW="380px">
                    {selectedGroupContacts.map((p) => (
                      <Flex key={p.id} direction="column" align="center" gap="1">
                        <PlugAvatar
                          contact={p}
                          level={effectiveSys}
                          size={selectedGroupContacts.length <= 2 ? 96 : 78}
                          rounded="18px"
                          showLedBars={selectedGroupContacts.length <= 2}
                        />
                        <Text fontSize="11px" fontWeight="700" color={effectiveSys > 0.08 ? p.color : '#86a690'}>
                          {p.name.replace(/^Prof\.\s*/i, '').split(' ')[0]}
                        </Text>
                      </Flex>
                    ))}
                    {selectedIds.length === 0 && (
                      <Flex direction="column" align="center" gap="1">
                        <Flex
                          as="button"
                          type="button"
                          onClick={openNewPerson}
                          title="Cadastrar uma pessoa que não está na lista"
                          w="78px"
                          h="78px"
                          borderRadius="18px"
                          bg="#101d15"
                          border="1px dashed #32543c"
                          align="center"
                          justify="center"
                          fontSize="18px"
                          color="#7da388"
                          cursor="pointer"
                          _hover={{ borderColor: '#a5ff5b', color: '#a5ff5b' }}
                        >
                          +?
                        </Flex>
                        <Text fontSize="10.5px" color="#6f9079">+ Novos</Text>
                      </Flex>
                    )}
                  </Flex>
                  <Box textAlign="center">
                    <Text fontSize="14px" fontWeight="800" color={effectiveSys > 0.08 ? '#c084fc' : '#d5e6da'}>
                      {selectedIds.length > 0
                        ? `Sala com ${selectedIds.length} ${selectedIds.length === 1 ? 'pessoa' : 'pessoas'}`
                        : 'Sala em Grupo • Auto-Detectar Vozes'}
                    </Text>
                    <Text fontSize="11px" color="#6c8c75" fontFamily="ui-monospace, monospace">
                      {effectiveSys > 0.08 ? '● ÁUDIO DA CALL ATIVO' : '○ ÁUDIO DA CALL EM ESPERA'}
                    </Text>
                  </Box>
                </>
              )
            ) : (
              <>
                <PlugAvatar contact={singleContact} level={effectiveSys} size={114} rounded="20px" showLedBars />
                <Box textAlign="center">
                  <Text fontSize="15px" fontWeight="800" color={effectiveSys > 0.08 ? singleContact.color : '#d5e6da'}>
                    {singleContact.name}
                  </Text>
                  <Text fontSize="11px" color="#6c8c75" fontFamily="ui-monospace, monospace">
                    {effectiveSys > 0.08 ? '● ÁUDIO DA CALL ATIVO' : '○ ÁUDIO DA CALL EM ESPERA'}
                  </Text>
                </Box>
              </>
            )}
          </Flex>
        </SimpleGrid>
      </Box>

      {/* Local MLX Whisper + Biometrics Progress Card */}
      {(live.transcribing || live.last_completed_session) && (
        <Box bg="#0c151c" border="1px solid #203445" borderRadius="16px" p="4.5">
          <Flex justify="space-between" align="center" gap="3" flexWrap="wrap" mb="2">
            <Flex align="center" gap="2">
              <Text fontSize="13.5px" fontWeight="700" color="#eef5fb">
                {live.transcribing
                  ? `⚡ Whisper + Biometria transcrevendo ${live.transcribe_session}...`
                  : `✅ Última transcrição pronta: ${live.last_completed_session}`}
              </Text>
              <Box px="2" py="0.5" borderRadius="6px" bg="rgba(20, 241, 149, 0.14)" color="emerald" fontSize="10px" fontWeight="800">
                0 TOKENS
              </Box>
            </Flex>

            {live.transcribing ? (
              <Text fontSize="13px" fontWeight="800" color="phosphor" fontFamily="ui-monospace, monospace">
                {live.progress}%
              </Text>
            ) : (
              <chakra.button
                type="button"
                onClick={() => onOpenSession(live.last_completed_session)}
                px="3.5"
                py="1.5"
                borderRadius="9px"
                fontSize="12px"
                fontWeight="700"
                cursor="pointer"
                bg="phosphor"
                color="#071a0e"
                border="none"
              >
                Abrir Transcrição →
              </chakra.button>
            )}
          </Flex>

          {live.transcribing && (
            <>
              <Box w="100%" h="8px" bg="#162430" borderRadius="99px" overflow="hidden" mb="1.5">
                <Box h="100%" w={`${live.progress}%`} bg="linear-gradient(90deg, #a5ff5b, #14f195, #c084fc)" transition="width 0.3s ease" />
              </Box>
              <Text fontSize="11.5px" color="#89a1b8">{live.progress_msg}</Text>
            </>
          )}
        </Box>
      )}
    </Flex>
  );
}
