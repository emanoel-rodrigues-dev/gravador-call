import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Box, Flex, SimpleGrid, Text, chakra } from '@chakra-ui/react';
import { PlugAvatar } from '../components/PlugAvatar';
import { SceneBar } from '../components/SceneBar';
import { AtaTarefas } from '../components/AtaTarefas';

const TranscriptRow = React.memo(function TranscriptRow({
  seg,
  contact,
  isPlayingHere,
  isSelf,
  isEditing,
  speakersSummary,
  onSeek,
  onToggleEdit,
  onReassign,
}) {
  return (
    <Flex
      className="chat-row"
      onClick={() => onSeek(seg.start)}
      gap="3"
      p="3"
      borderRadius="13px"
      cursor="pointer"
      bg={isPlayingHere ? 'rgba(165, 255, 91, 0.1)' : '#0f1820'}
      border="1px solid"
      borderColor={isPlayingHere ? 'phosphor' : '#1a2936'}
      transition="background 0.14s ease, border-color 0.14s ease"
    >
      <PlugAvatar contact={contact} level={isPlayingHere ? 0.65 : 0} size={40} rounded="50%" />
      <Box flex="1" minW="0">
        <Flex align="center" gap="2" mb="0.5" flexWrap="wrap">
          <Text fontSize="12.5px" fontWeight="700" color={contact.color || '#e2ecf5'}>
            {seg.speaker}
          </Text>
          <Text
            fontSize="10.5px"
            fontFamily="ui-monospace, monospace"
            color="#6f879e"
            bg="#0a1117"
            px="1.5"
            py="0.5"
            borderRadius="5px"
          >
            {seg.timestamp}
          </Text>
          {!isSelf && (
            <chakra.button
              type="button"
              title="Trocar quem falou nesta frase"
              onClick={(e) => {
                e.stopPropagation();
                onToggleEdit(seg._origIdx);
              }}
              px="1.5"
              py="0"
              borderRadius="5px"
              bg="transparent"
              color="#5d768d"
              _hover={{ color: 'phosphor', bg: '#13202b' }}
              border="none"
              cursor="pointer"
              fontSize="10.5px"
            >
              ⇄
            </chakra.button>
          )}
          {isEditing && (
            <Flex gap="1" align="center" onClick={(e) => e.stopPropagation()}>
              {speakersSummary
                .filter((sp) => sp.speaker_id !== seg.speaker_id)
                .map((sp) => (
                  <chakra.button
                    key={sp.speaker_id}
                    type="button"
                    onClick={() => onReassign(seg._origIdx, sp.speaker_id, sp.speaker)}
                    px="2"
                    py="0.5"
                    borderRadius="6px"
                    fontSize="10.5px"
                    fontWeight="700"
                    bg="#13222e"
                    color="#cce0f2"
                    border="1px solid #263e52"
                    cursor="pointer"
                  >
                    → {sp.speaker}
                  </chakra.button>
                ))}
            </Flex>
          )}
        </Flex>
        <Text fontSize="13px" color="#d5e2ee" lineHeight="1.55">
          {seg.text}
        </Text>
      </Box>
    </Flex>
  );
});

function formatSessionDate(id) {
  const m = id.match(/(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})/);
  if (!m) return id;
  const [, d, hh, mm] = m;
  const [y, mo, day] = d.split('-');
  return `${day}/${mo}/${y} às ${hh}:${mm}`;
}

const UNKNOWN_COLORS = ['#c084fc', '#38bdf8', '#fbbf24', '#fb7185', '#14f195', '#f97316'];

export function HistoryView({
  sessions,
  sessionsTotal = 0,
  onLoadMoreSessions,
  selectedId,
  onSelectId,
  contacts,
  live,
  scenes = [],
  activeScene,
  onSelectScene,
  onUploadScene,
  onRefreshSessions,
  onRefreshContacts,
}) {
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [speakerFilter, setSpeakerFilter] = useState(null);
  const [copied, setCopied] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [isAudioPlaying, setIsAudioPlaying] = useState(false);
  const [talkPulse, setTalkPulse] = useState(0);
  const [showReplayStage, setShowReplayStage] = useState(true);
  const [showRetranscribe, setShowRetranscribe] = useState(false);

  // Opções de transcrição (suporta Grupo Multi-Vozes OU 1-a-1!)
  const [trMulti, setTrMulti] = useState(true);
  const [trMode, setTrMode] = useState('reuniao');
  const [trLang, setTrLang] = useState('pt');
  const [trSingleId, setTrSingleId] = useState('');
  const [trSelectedIds, setTrSelectedIds] = useState([]);

  // Estado para renomear qualquer speaker ("Pessoa 1" -> nome real) + salvar voz
  const [renamingSpeaker, setRenamingSpeaker] = useState(null); // { speaker_id, speaker }
  const [renameInput, setRenameInput] = useState('');
  const [saveToVoicebank, setSaveToVoicebank] = useState(true);
  const [renameFeedback, setRenameFeedback] = useState('');

  // Estado para inverter 2 participantes + corrigir vozes/
  const [swappingOpen, setSwappingOpen] = useState(false);
  const [swapA, setSwapA] = useState('');
  const [swapB, setSwapB] = useState('');
  const [swapUpdateVoices, setSwapUpdateVoices] = useState(true);
  const [swappingBusy, setSwappingBusy] = useState(false);

  // Estado para corrigir uma única fala isolada + carregamento em lotes leves (60fps)
  const [editingSegIdx, setEditingSegIdx] = useState(null);
  const [visibleCount, setVisibleCount] = useState(80);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const [cleaningEcho, setCleaningEcho] = useState(false);
  const [echoMsg, setEchoMsg] = useState('');
  const [ataBusy, setAtaBusy] = useState(false);
  const [ataMsg, setAtaMsg] = useState(null);

  const audioRef = useRef(null);

  const selfContact = contacts.find((c) => c.is_self) || { id: 'me', name: 'Você', initials: 'VC', color: '#a5ff5b', avatar: {} };
  const isSelfSpeaker = (sid) => sid === selfContact.id || sid === 'me';
  const participants = contacts.filter((c) => !c.is_self && c.id !== 'equipe');
  const singleContact = participants.find((c) => c.id === trSingleId) || participants[0] || { id: 'participante', name: 'Participante' };

  const loadDetail = async (sid) => {
    if (!sid) return;
    setLoading(true);
    setRenamingSpeaker(null);
    setSwappingOpen(false);
    setEditingSegIdx(null);
    setVisibleCount(80);
    setConfirmDelete(false);
    setShowRetranscribe(false);
    setEchoMsg('');
    setAtaMsg(null);
    try {
      const r = await fetch(`/api/sessions/${encodeURIComponent(sid)}`);
      if (r.ok) setDetail(await r.json());
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setSpeakerFilter(null);
    if (selectedId) loadDetail(selectedId);
  }, [selectedId]);

  useEffect(() => {
    if (!isAudioPlaying) {
      setTalkPulse(0);
      return;
    }
    let step = 0;
    const id = setInterval(() => {
      step += 1;
      const levels = [0.22, 0.58, 0.34, 0.72, 0.18, 0.52];
      setTalkPulse(levels[step % levels.length]);
    }, 120);
    return () => clearInterval(id);
  }, [isAudioPlaying]);

  useEffect(() => {
    if (!live.transcribing && live.last_completed_session === selectedId) {
      loadDetail(selectedId);
      onRefreshSessions();
    }
  }, [live.transcribing, live.last_completed_session]);

  const toggleGroupMember = (cid) => {
    setTrSelectedIds((prev) => (prev.includes(cid) ? prev.filter((x) => x !== cid) : [...prev, cid]));
  };

  const handleTranscribeNow = async () => {
    if (!selectedId) return;
    setShowRetranscribe(false);
    await fetch(`/api/transcribe/${encodeURIComponent(selectedId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mode: trMode,
        language: trLang,
        multi_speaker: trMulti,
        participant_ids: trMulti ? trSelectedIds : [singleContact.id],
        participant_id: trMulti ? 'participante' : singleContact.id,
        participant_name: trMulti ? 'Participante' : singleContact.name,
      }),
    });
  };

  const handleRenameSubmit = async (e) => {
    e.preventDefault();
    if (!renamingSpeaker || !renameInput.trim() || !selectedId) return;
    const res = await fetch(`/api/sessions/${encodeURIComponent(selectedId)}/rename-speaker`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        old_speaker_id: renamingSpeaker.speaker_id,
        new_name: renameInput.trim(),
        save_to_voicebank: saveToVoicebank,
      }),
    });
    if (res.ok) {
      const data = await res.json();
      setDetail((prev) => (prev ? { ...prev, transcript: data.transcript } : prev));
      setRenameFeedback(
        data.voice_saved
          ? `Renomeado para "${renameInput.trim()}" e amostra salva no Banco de Vozes (próximas calls reconhecem sozinhas!).`
          : `Todas as falas renomeadas para "${renameInput.trim()}"!`
      );
      setRenamingSpeaker(null);
      setRenameInput('');
      if (onRefreshContacts) onRefreshContacts();
      setTimeout(() => setRenameFeedback(''), 4000);
    }
  };

  const handleOpenSwap = () => {
    const ext = speakersSummary.filter((s) => !isSelfSpeaker(s.speaker_id));
    if (ext.length >= 2) {
      setSwapA(ext[0].speaker_id);
      setSwapB(ext[1].speaker_id);
    }
    setRenamingSpeaker(null);
    setSwappingOpen((v) => !v);
  };

  const handleSwapSubmit = async (e) => {
    e.preventDefault();
    if (!selectedId || !swapA || !swapB || swapA === swapB) return;
    setSwappingBusy(true);
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(selectedId)}/swap-speakers`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          speaker_a_id: swapA,
          speaker_b_id: swapB,
          update_voicebank: swapUpdateVoices,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        setDetail((prev) => (prev ? { ...prev, transcript: data.transcript } : prev));
        setSwappingOpen(false);
        setRenameFeedback(
          data.voices_updated?.length
            ? `Vozes invertidas (${data.swapped_count} falas) e amostras em vozes/ atualizadas (${data.voices_updated.join(', ')})!`
            : `Vozes invertidas em ${data.swapped_count} falas!`
        );
        if (onRefreshContacts) onRefreshContacts();
        setTimeout(() => setRenameFeedback(''), 5500);
      }
    } finally {
      setSwappingBusy(false);
    }
  };

  const handleToggleEditSeg = useCallback((origIdx) => {
    setEditingSegIdx((prev) => (prev === origIdx ? null : origIdx));
  }, []);

  const handleReassignSegment = useCallback(async (origIdx, newSpeakerId, newSpeakerName) => {
    if (!selectedId) return;
    setEditingSegIdx(null);
    const res = await fetch(`/api/sessions/${encodeURIComponent(selectedId)}/reassign-segment`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        segment_index: origIdx,
        speaker_id: newSpeakerId,
        speaker_name: newSpeakerName,
      }),
    });
    if (res.ok) {
      const data = await res.json();
      setDetail((prev) => (prev ? { ...prev, transcript: data.transcript } : prev));
    }
  }, [selectedId]);

  const handleDeleteSession = async () => {
    if (!selectedId) return;
    const res = await fetch(`/api/sessions/${encodeURIComponent(selectedId)}`, { method: 'DELETE' });
    if (res.ok) {
      setConfirmDelete(false);
      setDetail(null);
      const remaining = sessions.filter((s) => s.id !== selectedId);
      onSelectId(remaining[0]?.id || null);
      onRefreshSessions();
    }
  };

  const handleCleanEcho = async () => {
    if (!selectedId) return;
    setCleaningEcho(true);
    setEchoMsg('');
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(selectedId)}/clean-echo`, { method: 'POST' });
      const data = await res.json();
      if (data.ok) {
        setDetail((prev) => (prev ? { ...prev, has_clean_audio: true, preferred_audio_url: data.preferred_audio_url } : prev));
        setEchoMsg(`Eco removido (-${data.aec.erle_db} dB • atraso corrigido em ${data.aec.lag_ms}ms)! Dê play agora.`);
      }
    } finally {
      setCleaningEcho(false);
    }
  };

  const handleGenerateAta = async () => {
    const sid = selectedId;
    if (!sid || ataBusy) return;
    setAtaBusy(true);
    setAtaMsg(null);
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sid)}/ata`, { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        setDetail((prev) => (prev && prev.id === sid ? { ...prev, ata_file: data.arquivo, ata_tarefas: data.tarefas } : prev));
        setAtaMsg({ ok: true, text: `Ata salva em reunioes/${data.arquivo}` });
      } else {
        setAtaMsg({ ok: false, text: data.detail || 'Não foi possível gerar a ata.' });
      }
    } catch {
      setAtaMsg({ ok: false, text: 'Sem conexão com o servidor local.' });
    } finally {
      setAtaBusy(false);
    }
  };

  const seekAudio = useCallback((sec) => {
    if (!audioRef.current) return;
    audioRef.current.currentTime = Math.max(0, sec);
    audioRef.current.play().catch(() => {});
  }, []);

  const handleCopyForAI = () => {
    if (!detail?.transcript) return;
    const t = detail.transcript;
    const intro =
      t.mode === 'ingles'
        ? 'Analise esta transcrição da minha aula de inglês e gere: 1) Resumo do que foi ensinado e dever de casa; 2) Tabela de erros de gramática (Como falei ❌ vs Forma correta ✅); 3) Vocabulário e treinos práticos.\n\n'
        : `Analise esta transcrição de reunião e gere uma Ata Executiva com: 1) Resumo Executivo e Regras de Negócio; 2) Decisões Técnicas; 3) Lista de Tarefas (Action Items) separando o que é meu (${selfContact.name}) vs cada participante.\n\n`;
    const body = t.segments.map((s) => `[${s.timestamp}] ${s.speaker}: ${s.text}`).join('\n');
    navigator.clipboard.writeText(intro + body).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2400);
    });
  };

  const segments = detail?.transcript?.segments || [];
  const indexedSegments = segments.map((s, origIdx) => ({ ...s, _origIdx: origIdx }));
  const speakersSummary = detail?.transcript?.stats?.speakers || [];
  const activeSegment = segments.find((s) => currentTime >= s.start && currentTime <= s.end + 0.35) || null;
  const externalSpeakers = speakersSummary.filter((s) => !isSelfSpeaker(s.speaker_id));
  const filteredSpeaker = speakersSummary.find((sp) => sp.speaker_id === speakerFilter) || null;
  const speakerSegments = filteredSpeaker
    ? indexedSegments.filter((s) => s.speaker_id === filteredSpeaker.speaker_id)
    : indexedSegments;
  const filteredSegments = search.trim()
    ? speakerSegments.filter(
        (s) =>
          s.text.toLowerCase().includes(search.toLowerCase()) ||
          s.speaker.toLowerCase().includes(search.toLowerCase())
      )
    : speakerSegments;
  const toggleSpeakerFilter = (speakerId) => {
    setSpeakerFilter((prev) => (prev === speakerId ? null : speakerId));
    setVisibleCount(80);
  };

  const displayedSegments = search.trim() ? filteredSegments : filteredSegments.slice(0, visibleCount);
  const hasMoreSegments = !search.trim() && filteredSegments.length > visibleCount;
  const isTranscribingThis = live.transcribing && live.transcribe_session === selectedId;

  const findContactForSpeaker = (speakerName, speakerId) => {
    if (isSelfSpeaker(speakerId)) return selfContact;
    const found = contacts.find(
      (c) => c.id === speakerId || c.name.toLowerCase() === (speakerName || '').toLowerCase()
    );
    if (found) return found;
    // Gera cor & iniciais consistentes para Pessoa 1, Pessoa 2, Pessoa 3...
    let hash = 0;
    const key = speakerId || speakerName || 'p';
    for (let i = 0; i < key.length; i++) hash = (hash * 31 + key.charCodeAt(i)) % 997;
    const color = UNKNOWN_COLORS[hash % UNKNOWN_COLORS.length];
    const parts = (speakerName || 'P').split(' ').filter(Boolean);
    const initials = parts.length >= 2 ? (parts[0][0] + parts[1][0]).toUpperCase() : (parts[0] || 'P').slice(0, 2).toUpperCase();
    return { id: speakerId, name: speakerName, initials, color, avatar: {} };
  };

  // Mapa estável de contatos por speaker para não quebrar React.memo
  const contactLookup = useMemo(() => {
    const cache = {};
    for (const s of segments) {
      const k = `${s.speaker_id}|${s.speaker}`;
      if (!cache[k]) cache[k] = findContactForSpeaker(s.speaker, s.speaker_id);
    }
    return cache;
  }, [segments, contacts]);

  const renderTranscribeBox = () => (
    <Box bg="#0f1820" border="1px dashed #293e4f" borderRadius="14px" p="4.5">
      <Flex justify="space-between" align="center" mb="2" flexWrap="wrap" gap="2">
        <Text fontSize="14.5px" fontWeight="700" color="#eef5fb">
          {detail?.has_transcript ? 'Retranscrever com novas opções (0 tokens)' : 'Transcrever localmente no Apple Silicon (0 tokens)'}
        </Text>
        <Flex gap="1.5">
          <chakra.button
            type="button"
            onClick={() => setTrMulti(true)}
            px="2.5"
            py="1"
            borderRadius="8px"
            fontSize="11px"
            fontWeight="700"
            cursor="pointer"
            bg={trMulti ? 'rgba(165, 255, 91, 0.16)' : '#0b1218'}
            color={trMulti ? 'phosphor' : '#8aa1b8'}
            border="1px solid"
            borderColor={trMulti ? 'phosphor' : '#1f303e'}
          >
            👥 Reunião em Grupo (Multi-Vozes)
          </chakra.button>
          <chakra.button
            type="button"
            onClick={() => setTrMulti(false)}
            px="2.5"
            py="1"
            borderRadius="8px"
            fontSize="11px"
            fontWeight="700"
            cursor="pointer"
            bg={!trMulti ? 'rgba(192, 132, 252, 0.18)' : '#0b1218'}
            color={!trMulti ? 'violet' : '#8aa1b8'}
            border="1px solid"
            borderColor={!trMulti ? 'violet' : '#1f303e'}
          >
            👤 Call 1-a-1
          </chakra.button>
        </Flex>
      </Flex>

      <Text fontSize="12px" color="#8097ac" mb="3">
        {trMulti
          ? 'Identifica automaticamente vozes cadastradas em vozes/ e separa pessoas novas como Pessoa 1, Pessoa 2, Pessoa 3!'
          : 'Modo direto 1-a-1: Microfone = Você • Áudio da call = pessoa selecionada abaixo.'}
      </Text>

      <SimpleGrid columns={{ base: 1, sm: trMulti ? 2 : 3 }} gap="2.5" mb="3">
        <chakra.select value={trMode} onChange={(e) => setTrMode(e.target.value)} p="2" borderRadius="8px" bg="#0b1218" color="#e6eef5" border="1px solid #223545" fontSize="12px">
          <option value="reuniao">Modo: Reunião Dev</option>
          <option value="ingles">Modo: Aula de Inglês</option>
          <option value="geral">Modo: Geral</option>
        </chakra.select>
        <chakra.select value={trLang} onChange={(e) => setTrLang(e.target.value)} p="2" borderRadius="8px" bg="#0b1218" color="#e6eef5" border="1px solid #223545" fontSize="12px">
          <option value="pt">Idioma: Português</option>
          <option value="auto">Idioma: Auto (PT/EN)</option>
          <option value="en">Idioma: Inglês</option>
        </chakra.select>
        {!trMulti && (
          <chakra.select value={trSingleId} onChange={(e) => setTrSingleId(e.target.value)} p="2" borderRadius="8px" bg="#0b1218" color="#e6eef5" border="1px solid #223545" fontSize="12px">
            {participants.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </chakra.select>
        )}
      </SimpleGrid>

      {trMulti && (
        <Box mb="3.5">
          <Text fontSize="10.5px" fontWeight="700" color="#6d859c" mb="1.5">
            FILTRAR VOZES DA SALA (OPCIONAL — VAZIO = BUSCA EM TODO BANCO DE VOZES + DETECTA NOVOS):
          </Text>
          <Flex gap="1.5" flexWrap="wrap">
            {participants.map((p) => {
              const picked = trSelectedIds.includes(p.id);
              return (
                <chakra.button
                  key={p.id}
                  type="button"
                  onClick={() => toggleGroupMember(p.id)}
                  px="2.5"
                  py="1"
                  borderRadius="999px"
                  fontSize="11px"
                  fontWeight="600"
                  cursor="pointer"
                  bg={picked ? `${p.color}22` : '#0a1117'}
                  color={picked ? p.color : '#8da3b8'}
                  border="1px solid"
                  borderColor={picked ? p.color : '#1e2f3d'}
                >
                  {picked ? '✓ ' : '+ '}{p.name}
                </chakra.button>
              );
            })}
          </Flex>
        </Box>
      )}

      <Flex gap="2" align="center">
        <chakra.button
          type="button"
          disabled={live.transcribing}
          onClick={handleTranscribeNow}
          px="5"
          py="2.5"
          borderRadius="11px"
          fontSize="13px"
          fontWeight="800"
          cursor="pointer"
          bg="phosphor"
          color="#071a0e"
          border="none"
        >
          ⚡ Transcrever Agora Localmente (0 tokens)
        </chakra.button>
        {showRetranscribe && (
          <chakra.button
            type="button"
            onClick={() => setShowRetranscribe(false)}
            px="3"
            py="2"
            borderRadius="9px"
            fontSize="12px"
            bg="transparent"
            color="#8aa1b8"
            border="1px solid #223545"
            cursor="pointer"
          >
            Cancelar
          </chakra.button>
        )}
      </Flex>
    </Box>
  );

  return (
    <SimpleGrid columns={{ base: 1, lg: 12 }} gap="5" alignItems="start">
      {/* Left Sidebar: All Recordings */}
      <Box
        gridColumn={{ base: 'span 1', lg: 'span 4' }}
        bg="#0c141a"
        border="1px solid #1c2c38"
        borderRadius="18px"
        p="4"
        maxH={{ lg: 'calc(100vh - 150px)' }}
        overflowY="auto"
      >
        <Flex justify="space-between" align="center" mb="3">
          <Text fontSize="12px" fontWeight="800" color="#9ab1c7" letterSpacing="0.06em" fontFamily="ui-monospace, monospace">
            SUAS GRAVAÇÕES ({sessionsTotal || sessions.length})
          </Text>
          <chakra.button
            type="button"
            onClick={onRefreshSessions}
            fontSize="11px"
            px="2"
            py="0.5"
            borderRadius="6px"
            bg="#121e28"
            color="#8aa2b8"
            border="1px solid #1e2f3d"
            cursor="pointer"
          >
            ↻ Atualizar
          </chakra.button>
        </Flex>

        <Flex direction="column" gap="2">
          {sessions.map((s) => {
            const active = s.id === selectedId;
            return (
              <chakra.button
                key={s.id}
                type="button"
                textAlign="left"
                onClick={() => onSelectId(s.id)}
                p="3"
                borderRadius="12px"
                cursor="pointer"
                bg={active ? 'rgba(165, 255, 91, 0.1)' : '#0f1820'}
                border="1px solid"
                borderColor={active ? 'phosphor' : '#1a2936'}
                _hover={{ borderColor: 'rgba(165, 255, 91, 0.5)' }}
              >
                <Flex justify="space-between" align="center" gap="2" mb="1">
                  <Text fontSize="12.5px" fontWeight="700" color={active ? '#f1f7f2' : '#d5e2ee'} noOfLines={1}>
                    {formatSessionDate(s.id)}
                  </Text>
                  <Box
                    px="1.5"
                    py="0.5"
                    borderRadius="5px"
                    fontSize="9.5px"
                    fontWeight="800"
                    bg={s.has_transcript ? 'rgba(20, 241, 149, 0.15)' : '#17232e'}
                    color={s.has_transcript ? 'emerald' : '#7b92a8'}
                    flexShrink="0"
                  >
                    {s.has_transcript ? '✓ TRANSCRITA' : 'SÓ ÁUDIO'}
                  </Box>
                </Flex>
                <Flex justify="space-between" fontSize="11px" color="#758ca2" fontFamily="ui-monospace, monospace">
                  <span>{s.dual_channel ? '2 canais (Mic+Call)' : '1 canal'}</span>
                  <span>{s.size_mb} MB</span>
                </Flex>
              </chakra.button>
            );
          })}
          {onLoadMoreSessions && sessions.length < sessionsTotal && (
            <chakra.button
              type="button"
              onClick={onLoadMoreSessions}
              py="2.5"
              borderRadius="12px"
              fontSize="12px"
              fontWeight="700"
              bg="#121e28"
              color="#8aa2b8"
              border="1px dashed #1e2f3d"
              cursor="pointer"
            >
              Carregar mais ({sessionsTotal - sessions.length} restantes)
            </chakra.button>
          )}
        </Flex>
      </Box>

      {/* Right Workspace */}
      <Box
        gridColumn={{ base: 'span 1', lg: 'span 8' }}
        bg="#0c141a"
        border="1px solid #1c2c38"
        borderRadius="18px"
        p="5"
        minH="460px"
      >
        {!selectedId ? (
          <Flex align="center" justify="center" minH="380px" color="#6c849b" fontSize="14px">
            Selecione uma gravação à esquerda.
          </Flex>
        ) : loading && !detail ? (
          <Flex align="center" justify="center" minH="380px" color="#8aa2b8">
            Carregando sessão...
          </Flex>
        ) : (
          <Flex direction="column" gap="4">
            {/* Header + Export Buttons */}
            <Flex justify="space-between" align="flex-start" gap="3" flexWrap="wrap">
              <Box>
                <Text fontSize="17px" fontWeight="800" color="#f2f7fb">
                  {formatSessionDate(selectedId)}
                </Text>
                <Text fontSize="11.5px" color="#7890a6" fontFamily="ui-monospace, monospace">
                  {selectedId}
                </Text>
              </Box>

              <Flex gap="2" flexWrap="wrap" align="center">
                {detail?.has_transcript && (
                  <>
                    <chakra.button
                      type="button"
                      onClick={handleCopyForAI}
                      px="3.5"
                      py="2"
                      borderRadius="10px"
                      fontSize="12px"
                      fontWeight="800"
                      cursor="pointer"
                      bg="phosphor"
                      color="#071a0e"
                      border="none"
                    >
                      {copied ? '✓ Copiado! Cole na IA' : '📋 Copiar p/ IA (~2k tokens)'}
                    </chakra.button>
                    <chakra.button
                      type="button"
                      onClick={handleGenerateAta}
                      disabled={ataBusy}
                      title="Confira os nomes de quem falou antes: a ata usa a transcrição como está"
                      px="3.5"
                      py="2"
                      borderRadius="10px"
                      fontSize="12px"
                      fontWeight="800"
                      cursor={ataBusy ? 'wait' : 'pointer'}
                      bg="#12202b"
                      color="phosphor"
                      border="1px solid"
                      borderColor="phosphor"
                      opacity={ataBusy ? 0.7 : 1}
                    >
                      {ataBusy ? '⏳ Gerando ata...' : detail?.ata_file ? '📝 Gerar ata de novo' : '📝 Gerar ata (Claude)'}
                    </chakra.button>
                    {ataMsg && (
                      <Text w="100%" fontSize="11px" fontWeight="600" px="1" overflowWrap="anywhere" color={ataMsg.ok ? 'emerald' : '#ff8a8a'}>
                        {ataMsg.ok ? '✓ ' : '⚠ '}
                        {ataMsg.text}
                      </Text>
                    )}
                    <chakra.a
                      href={`/api/sessions/${encodeURIComponent(selectedId)}/export/md`}
                      px="3"
                      py="2"
                      borderRadius="10px"
                      fontSize="12px"
                      fontWeight="700"
                      bg="#12202b"
                      color="#c7daec"
                      border="1px solid #223545"
                      textDecoration="none"
                    >
                      ↓ .md
                    </chakra.a>
                    <chakra.a
                      href={`/api/sessions/${encodeURIComponent(selectedId)}/export/txt`}
                      px="3"
                      py="2"
                      borderRadius="10px"
                      fontSize="12px"
                      fontWeight="700"
                      bg="#12202b"
                      color="#c7daec"
                      border="1px solid #223545"
                      textDecoration="none"
                    >
                      ↓ .txt
                    </chakra.a>
                    <chakra.button
                      type="button"
                      onClick={() => setShowRetranscribe((v) => !v)}
                      px="2.5"
                      py="2"
                      borderRadius="10px"
                      fontSize="11.5px"
                      fontWeight="600"
                      bg="#12202b"
                      color="#9ab1c7"
                      border="1px solid #223545"
                      cursor="pointer"
                    >
                      ↻ Retranscrever
                    </chakra.button>
                  </>
                )}
                {!isTranscribingThis && !confirmDelete && (
                  <chakra.button
                    type="button"
                    title="Excluir gravação do disco"
                    onClick={() => setConfirmDelete(true)}
                    px="2.5"
                    py="2"
                    borderRadius="10px"
                    fontSize="11.5px"
                    fontWeight="600"
                    bg="#16141a"
                    color="#f87171"
                    border="1px solid rgba(248, 113, 113, 0.3)"
                    cursor="pointer"
                  >
                    🗑️
                  </chakra.button>
                )}
                {confirmDelete && (
                  <Flex gap="1.5" align="center">
                    <chakra.button
                      type="button"
                      onClick={handleDeleteSession}
                      px="2.5"
                      py="2"
                      borderRadius="9px"
                      fontSize="11px"
                      fontWeight="800"
                      bg="#ef4444"
                      color="#fff"
                      border="none"
                      cursor="pointer"
                    >
                      Confirmar exclusão
                    </chakra.button>
                    <chakra.button
                      type="button"
                      onClick={() => setConfirmDelete(false)}
                      px="2"
                      py="2"
                      borderRadius="9px"
                      fontSize="11px"
                      bg="#12202b"
                      color="#9ab1c7"
                      border="1px solid #223545"
                      cursor="pointer"
                    >
                      Cancelar
                    </chakra.button>
                  </Flex>
                )}
              </Flex>
            </Flex>

            {detail?.ata_file && Array.isArray(detail?.ata_tarefas) && detail?.transcript?.mode !== 'ingles' && (
              <AtaTarefas
                sessionId={selectedId}
                tarefas={detail.ata_tarefas}
                onChange={(tarefas) => setDetail((prev) => (prev && prev.id === selectedId ? { ...prev, ata_tarefas: tarefas } : prev))}
                onSeek={seekAudio}
              />
            )}

            {/* Animated Scenic Replay Stage! */}
            {detail?.has_transcript && speakersSummary.length > 0 && showReplayStage && (
              <Box
                position="relative"
                overflow="hidden"
                borderRadius="16px"
                border="1px solid #223545"
                p="4"
                bg="console"
                style={
                  activeScene?.url
                    ? {
                        backgroundImage: `linear-gradient(180deg, rgba(6, 10, 16, 0.58) 0%, rgba(6, 10, 16, 0.34) 48%, rgba(6, 10, 16, 0.78) 100%), url("${activeScene.url}")`,
                        backgroundSize: 'cover',
                        backgroundPosition: 'center',
                      }
                    : undefined
                }
              >
                <Flex justify="space-between" align="center" mb="3" gap="2" flexWrap="wrap">
                  <Text fontFamily="ui-monospace, monospace" fontSize="10.5px" fontWeight="800" color="phosphor" letterSpacing="0.06em" textShadow="0 1px 6px rgba(0,0,0,0.9)">
                    🎭 PALCO DE REPLAY • {isAudioPlaying && activeSegment ? `FALANDO AGORA: ${activeSegment.speaker.toUpperCase()}` : 'DÊ PLAY PARA VER OS PERSONAGENS CONVERSANDO'}
                  </Text>
                  <Flex gap="1.5" align="center" flexWrap="wrap">
                    <SceneBar
                      scenes={scenes}
                      activeSceneId={activeScene?.id}
                      onSelectScene={onSelectScene}
                      onUploadScene={onUploadScene}
                    />
                    <chakra.button
                      type="button"
                      onClick={() => setShowReplayStage(false)}
                      px="2"
                      py="1"
                      borderRadius="999px"
                      fontSize="10px"
                      fontWeight="700"
                      bg="rgba(8, 14, 20, 0.72)"
                      color="#9ab1c7"
                      border="1px solid rgba(148,163,184,0.25)"
                      cursor="pointer"
                    >
                      ✕ Ocultar
                    </chakra.button>
                  </Flex>
                </Flex>

                <Flex justify="center" align="center" gap="4" flexWrap="wrap" py="2">
                  {speakersSummary.slice(0, 6).map((sp) => {
                    const c = findContactForSpeaker(sp.speaker, sp.speaker_id);
                    const speakingNow = Boolean(isAudioPlaying && activeSegment && activeSegment.speaker_id === sp.speaker_id);
                    return (
                      <Flex
                        key={sp.speaker_id}
                        as="button"
                        type="button"
                        title={`Mostrar só as falas de ${sp.speaker}`}
                        aria-pressed={speakerFilter === sp.speaker_id}
                        onClick={() => toggleSpeakerFilter(sp.speaker_id)}
                        cursor="pointer"
                        direction="column"
                        align="center"
                        gap="1.5"
                        px="3.5"
                        py="2.5"
                        borderRadius="14px"
                        bg="rgba(8, 14, 18, 0.72)"
                        backdropFilter="blur(8px)"
                        border="1px solid"
                        borderColor={speakingNow ? c.color || 'phosphor' : 'rgba(148, 163, 184, 0.22)'}
                        boxShadow={speakingNow ? `0 0 24px ${c.color || '#a5ff5b'}55` : '0 6px 18px rgba(0,0,0,0.35)'}
                        transition="all 0.16s ease"
                      >
                        <PlugAvatar contact={c} level={speakingNow ? talkPulse : 0} size={74} rounded="18px" />
                        <Text fontSize="12px" fontWeight="800" color={speakingNow ? c.color : '#e2ecf5'}>
                          {sp.speaker}
                        </Text>
                        <Text fontSize="10px" fontFamily="ui-monospace, monospace" color={speakingNow ? 'phosphor' : '#8aa2b8'}>
                          {speakingNow ? '● FALANDO' : `${sp.pct}%`}
                        </Text>
                      </Flex>
                    );
                  })}
                </Flex>

                {activeSegment && (
                  <Box
                    mt="2.5"
                    px="3.5"
                    py="2"
                    borderRadius="10px"
                    bg="rgba(6, 10, 16, 0.8)"
                    border="1px solid rgba(165, 255, 91, 0.28)"
                    backdropFilter="blur(8px)"
                    textAlign="center"
                  >
                    <Text fontSize="12.5px" color="#f1f7fb" lineHeight="1.45">
                      <chakra.span fontWeight="800" color="phosphor" mr="1.5">{activeSegment.speaker}:</chakra.span>
                      “{activeSegment.text}”
                    </Text>
                  </Box>
                )}
              </Box>
            )}

            {detail?.preferred_audio_url && (
              <Box bg="#091016" p="2.5" borderRadius="12px" border="1px solid #182734">
                <audio
                  ref={audioRef}
                  controls
                  src={detail.preferred_audio_url}
                  onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                  onPlay={() => setIsAudioPlaying(true)}
                  onPause={() => setIsAudioPlaying(false)}
                  onEnded={() => setIsAudioPlaying(false)}
                />
                <Flex justify="space-between" align="center" mt="1.5" px="1" flexWrap="wrap" gap="2">
                  <Text fontSize="10.5px" color="#688096">
                    {detail.has_clean_audio
                      ? '🎧 Tocando áudio limpo (Cancelamento de Eco AEC ativo — sem voz duplicada!)'
                      : 'Dica: clique em qualquer fala abaixo para pular o áudio diretamente para aquele segundo exato.'}
                  </Text>
                  <Flex gap="1.5" align="center">
                    {detail?.has_transcript && !showReplayStage && (
                      <chakra.button
                        type="button"
                        onClick={() => setShowReplayStage(true)}
                        px="2.5"
                        py="1"
                        borderRadius="7px"
                        fontSize="10.5px"
                        fontWeight="700"
                        cursor="pointer"
                        bg="rgba(165, 255, 91, 0.12)"
                        color="phosphor"
                        border="1px solid rgba(165, 255, 91, 0.35)"
                      >
                        🎭 Mostrar Palco
                      </chakra.button>
                    )}
                    {detail.dual_channel && !detail.has_clean_audio && (
                      <chakra.button
                        type="button"
                        disabled={cleaningEcho}
                        onClick={handleCleanEcho}
                        px="2.5"
                        py="1"
                        borderRadius="7px"
                        fontSize="10.5px"
                        fontWeight="700"
                        cursor="pointer"
                        bg="rgba(56, 189, 248, 0.14)"
                        color="#7dd3fc"
                        border="1px solid rgba(56, 189, 248, 0.45)"
                      >
                        {cleaningEcho ? '⏳ Removendo eco...' : '🎧 Remover Eco (Sem Fone)'}
                      </chakra.button>
                    )}
                  </Flex>
                </Flex>
                {echoMsg && (
                  <Text fontSize="11px" color="emerald" fontWeight="600" mt="1" px="1">
                    ✓ {echoMsg}
                  </Text>
                )}
              </Box>
            )}

            {isTranscribingThis && (
              <Box bg="console" border="1px solid" borderColor="phosphor" borderRadius="14px" p="4">
                <Flex justify="space-between" mb="2" fontSize="12.5px">
                  <Text fontWeight="700" color="phosphor">⚡ Transcrevendo + Identificando Vozes no Apple Silicon (0 tokens)...</Text>
                  <Text fontWeight="800" color="phosphor" fontFamily="ui-monospace, monospace">{live.progress}%</Text>
                </Flex>
                <Box w="100%" h="7px" bg="#15281c" borderRadius="99px" overflow="hidden" mb="1.5">
                  <Box h="100%" w={`${live.progress}%`} bg="linear-gradient(90deg, #a5ff5b, #14f195)" transition="width 0.3s ease" />
                </Box>
                <Text fontSize="11.5px" color="#8db398">{live.progress_msg}</Text>
              </Box>
            )}

            {(!detail?.has_transcript || showRetranscribe) && !isTranscribingThis && renderTranscribeBox()}

            {detail?.has_transcript && (
              <>
                {/* Detected Speakers Strip with 1-Click Rename + Save Voice! */}
                {speakersSummary.length > 0 && (
                  <Box bg="#091016" p="3.5" borderRadius="13px" border="1px solid #182734">
                    <Flex justify="space-between" align="center" mb="2" flexWrap="wrap" gap="2">
                      <Text fontSize="10.5px" fontWeight="800" color="#7890a6" fontFamily="ui-monospace, monospace" letterSpacing="0.06em">
                        PARTICIPANTES DETECTADOS ({speakersSummary.length}) • ✏️ RENOMEAR OU ⇄ INVERTER VOZES
                      </Text>
                      <Flex align="center" gap="2.5">
                        {externalSpeakers.length >= 2 && (
                          <chakra.button
                            type="button"
                            onClick={handleOpenSwap}
                            px="2.5"
                            py="1"
                            borderRadius="7px"
                            fontSize="10.5px"
                            fontWeight="800"
                            cursor="pointer"
                            bg={swappingOpen ? 'rgba(251, 191, 36, 0.2)' : 'rgba(56, 189, 248, 0.14)'}
                            color={swappingOpen ? '#fbbf24' : '#7dd3fc'}
                            border="1px solid"
                            borderColor={swappingOpen ? '#fbbf24' : 'rgba(56, 189, 248, 0.4)'}
                          >
                            ⇄ Inverter 2 Vozes
                          </chakra.button>
                        )}
                        <Text fontSize="11px" fontFamily="ui-monospace, monospace" color="phosphor">
                          0 TOKENS • {detail.transcript.elapsed_sec}s ({detail.transcript.speed_factor}x)
                        </Text>
                      </Flex>
                    </Flex>
                    <Flex gap="2" flexWrap="wrap">
                      {speakersSummary.map((sp) => {
                        const c = findContactForSpeaker(sp.speaker, sp.speaker_id);
                        return (
                          <Flex
                            key={sp.speaker_id}
                            align="center"
                            gap="2"
                            px="2.5"
                            py="1.5"
                            borderRadius="999px"
                            bg={speakerFilter === sp.speaker_id ? `${c.color}2e` : '#0f1820'}
                            border="1px solid"
                            borderColor={speakerFilter === sp.speaker_id ? c.color : `${c.color}55`}
                            fontSize="11.5px"
                          >
                            <chakra.button
                              type="button"
                              title={`Mostrar só as falas de ${sp.speaker}`}
                              aria-pressed={speakerFilter === sp.speaker_id}
                              onClick={() => toggleSpeakerFilter(sp.speaker_id)}
                              display="flex"
                              alignItems="center"
                              gap="2"
                              bg="transparent"
                              border="none"
                              cursor="pointer"
                            >
                              <PlugAvatar contact={c} level={0} size={22} rounded="50%" />
                              <Text fontWeight="700" color={c.color}>{sp.speaker}</Text>
                              <Text fontSize="10.5px" color="#7f96ab" fontFamily="ui-monospace, monospace">{sp.pct}%</Text>
                            </chakra.button>
                            {!isSelfSpeaker(sp.speaker_id) && (
                              <chakra.button
                                type="button"
                                title="Renomear e salvar no Banco de Vozes"
                                onClick={() => {
                                  setRenamingSpeaker(sp);
                                  setRenameInput(sp.speaker.startsWith('Pessoa ') ? '' : sp.speaker);
                                }}
                                px="1"
                                bg="transparent"
                                border="none"
                                cursor="pointer"
                                fontSize="11px"
                              >
                                ✏️
                              </chakra.button>
                            )}
                          </Flex>
                        );
                      })}
                    </Flex>

                    {/* Inline Swap 2 Speakers Form */}
                    {swappingOpen && externalSpeakers.length >= 2 && (
                      <Box as="form" onSubmit={handleSwapSubmit} mt="3" pt="3" borderTop="1px solid #1b2b38">
                        <Flex gap="2.5" align="center" flexWrap="wrap">
                          <Text fontSize="12px" color="#b7cde0" fontWeight="700">
                            ⇄ Inverter:
                          </Text>
                          <chakra.select
                            value={swapA}
                            onChange={(e) => setSwapA(e.target.value)}
                            px="2.5"
                            py="1.5"
                            borderRadius="8px"
                            bg="#101b24"
                            color="#eef5fb"
                            border="1px solid #2b4357"
                            fontSize="12px"
                          >
                            {externalSpeakers.map((sp) => (
                              <option key={sp.speaker_id} value={sp.speaker_id}>{sp.speaker}</option>
                            ))}
                          </chakra.select>
                          <Text fontSize="13px" color="#fbbf24" fontWeight="800">↔</Text>
                          <chakra.select
                            value={swapB}
                            onChange={(e) => setSwapB(e.target.value)}
                            px="2.5"
                            py="1.5"
                            borderRadius="8px"
                            bg="#101b24"
                            color="#eef5fb"
                            border="1px solid #2b4357"
                            fontSize="12px"
                          >
                            {externalSpeakers.map((sp) => (
                              <option key={sp.speaker_id} value={sp.speaker_id}>{sp.speaker}</option>
                            ))}
                          </chakra.select>
                          <chakra.label display="inline-flex" alignItems="center" gap="1.5" fontSize="11.5px" color="#9ab1c7" cursor="pointer">
                            <input
                              type="checkbox"
                              checked={swapUpdateVoices}
                              onChange={(e) => setSwapUpdateVoices(e.target.checked)}
                            />
                            💾 Corrigir amostras em <code>vozes/</code> (acerta nas próximas calls!)
                          </chakra.label>
                          <chakra.button
                            type="submit"
                            disabled={swappingBusy || swapA === swapB}
                            px="3.5"
                            py="1.5"
                            borderRadius="8px"
                            fontSize="11.5px"
                            fontWeight="800"
                            bg="phosphor"
                            color="#071a0e"
                            border="none"
                            cursor="pointer"
                          >
                            {swappingBusy ? 'Invertendo...' : 'Inverter Agora'}
                          </chakra.button>
                          <chakra.button
                            type="button"
                            onClick={() => setSwappingOpen(false)}
                            px="2"
                            py="1.5"
                            borderRadius="8px"
                            fontSize="11.5px"
                            bg="transparent"
                            color="#7f96ab"
                            border="none"
                            cursor="pointer"
                          >
                            Cancelar
                          </chakra.button>
                        </Flex>
                      </Box>
                    )}

                    {/* Inline Rename + Save Voice Form */}
                    {renamingSpeaker && (
                      <Box as="form" onSubmit={handleRenameSubmit} mt="3" pt="3" borderTop="1px solid #1b2b38">
                        <Flex gap="2.5" align="center" flexWrap="wrap">
                          <Text fontSize="12px" color="#b7cde0">
                            Renomear <b>{renamingSpeaker.speaker}</b> para:
                          </Text>
                          <chakra.input
                            autoFocus
                            required
                            value={renameInput}
                            onChange={(e) => setRenameInput(e.target.value)}
                            placeholder="Ex: Prof. Ana"
                            px="2.5"
                            py="1.5"
                            borderRadius="8px"
                            bg="#101b24"
                            color="#eef5fb"
                            border="1px solid"
                            borderColor="phosphor"
                            fontSize="12px"
                            w="180px"
                          />
                          <chakra.label display="inline-flex" alignItems="center" gap="1.5" fontSize="11.5px" color="#9ab1c7" cursor="pointer">
                            <input
                              type="checkbox"
                              checked={saveToVoicebank}
                              onChange={(e) => setSaveToVoicebank(e.target.checked)}
                            />
                            💾 Salvar voz em <code>vozes/</code> (reconhecer sozinho nas próximas!)
                          </chakra.label>
                          <chakra.button
                            type="submit"
                            px="3"
                            py="1.5"
                            borderRadius="8px"
                            fontSize="11.5px"
                            fontWeight="800"
                            bg="phosphor"
                            color="#071a0e"
                            border="none"
                            cursor="pointer"
                          >
                            Aplicar
                          </chakra.button>
                          <chakra.button
                            type="button"
                            onClick={() => setRenamingSpeaker(null)}
                            px="2"
                            py="1.5"
                            borderRadius="8px"
                            fontSize="11.5px"
                            bg="transparent"
                            color="#7f96ab"
                            border="none"
                            cursor="pointer"
                          >
                            Cancelar
                          </chakra.button>
                        </Flex>
                      </Box>
                    )}

                    {renameFeedback && (
                      <Text mt="2" fontSize="11.5px" color="emerald" fontWeight="600">
                        ✓ {renameFeedback}
                      </Text>
                    )}
                  </Box>
                )}

                {/* Search Input */}
                <Flex justify="space-between" align="center" flexWrap="wrap" gap="2">
                  {filteredSpeaker ? (
                    <Flex align="center" gap="2.5">
                      <Text fontSize="12px" color="#cfe3d6">
                        Só as falas de <b>{filteredSpeaker.speaker}</b> ({speakerSegments.length})
                      </Text>
                      <chakra.button
                        type="button"
                        onClick={() => toggleSpeakerFilter(filteredSpeaker.speaker_id)}
                        px="2.5"
                        py="1"
                        borderRadius="7px"
                        fontSize="11px"
                        fontWeight="700"
                        bg="#12202b"
                        color="phosphor"
                        border="1px solid rgba(165, 255, 91, 0.35)"
                        cursor="pointer"
                      >
                        Ver todas
                      </chakra.button>
                    </Flex>
                  ) : (
                    <Text fontSize="11px" color="#688096">Clique numa pessoa para ver só as falas dela.</Text>
                  )}
                  <chakra.input
                    type="text"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="🔍 Buscar palavra ou nome na reunião..."
                    px="3"
                    py="1.5"
                    borderRadius="9px"
                    bg="#0e171f"
                    color="#eef5fb"
                    border="1px solid #203242"
                    fontSize="12px"
                    w={{ base: '100%', sm: '280px' }}
                  />
                </Flex>

                {/* Chat Transcript Feed (Memoized + Batched for 60fps on multi-hour calls!) */}
                <Flex key={filteredSpeaker?.speaker_id || 'todas'} direction="column" gap="2.5" maxH="480px" overflowY="auto" pr="1">
                  {displayedSegments.map((seg) => {
                    const isPlayingHere = currentTime >= seg.start && currentTime <= seg.end + 0.4;
                    const contact = contactLookup[`${seg.speaker_id}|${seg.speaker}`] || findContactForSpeaker(seg.speaker, seg.speaker_id);
                    return (
                      <TranscriptRow
                        key={seg._origIdx}
                        seg={seg}
                        contact={contact}
                        isPlayingHere={isPlayingHere}
                        isSelf={isSelfSpeaker(seg.speaker_id)}
                        isEditing={editingSegIdx === seg._origIdx}
                        speakersSummary={speakersSummary}
                        onSeek={seekAudio}
                        onToggleEdit={handleToggleEditSeg}
                        onReassign={handleReassignSegment}
                      />
                    );
                  })}
                  {hasMoreSegments && (
                    <Flex justify="center" gap="2" pt="2" pb="1">
                      <chakra.button
                        type="button"
                        onClick={() => setVisibleCount((c) => c + 80)}
                        px="4"
                        py="2"
                        borderRadius="9px"
                        fontSize="12px"
                        fontWeight="700"
                        bg="#12202b"
                        color="phosphor"
                        border="1px solid rgba(165, 255, 91, 0.35)"
                        cursor="pointer"
                      >
                        Carregar mais (+80 falas • restam {filteredSegments.length - visibleCount})
                      </chakra.button>
                      <chakra.button
                        type="button"
                        onClick={() => setVisibleCount(filteredSegments.length)}
                        px="3"
                        py="2"
                        borderRadius="9px"
                        fontSize="12px"
                        bg="#0e171f"
                        color="#8ea6bc"
                        border="1px solid #203242"
                        cursor="pointer"
                      >
                        Mostrar todas ({filteredSegments.length})
                      </chakra.button>
                    </Flex>
                  )}
                </Flex>
              </>
            )}
          </Flex>
        )}
      </Box>
    </SimpleGrid>
  );
}
