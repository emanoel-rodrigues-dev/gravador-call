import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ChakraProvider,
  Box,
  Flex,
  Text,
  chakra,
  createSystem,
  defaultConfig,
  defineConfig,
} from '@chakra-ui/react';
import { LiveStudioView } from './views/LiveStudioView';
import { HistoryView } from './views/HistoryView';
import { ContactsSettingsView } from './views/ContactsSettingsView';

const SESSIONS_PAGE = 10;

const system = createSystem(
  defaultConfig,
  defineConfig({
    preflight: false,
    theme: {
      tokens: {
        colors: {
          phosphor: { value: '#a5ff5b' },
          console: { value: '#0d1611' },
          circuit: { value: '#233b2a' },
          emerald: { value: '#14f195' },
          violet: { value: '#c084fc' },
        },
      },
    },
  })
);

function GravadorStudioApp() {
  const [tab, setTab] = useState('live'); // 'live' | 'history' | 'contacts'
  const [live, setLive] = useState({
    recording: false,
    elapsed: 0,
    elapsed_fmt: '00:00',
    mic: 0,
    sys: 0,
    transcribing: false,
    progress: 0,
    progress_msg: '',
    last_error: null,
    last_completed_session: null,
    active_participant: 'Participante',
  });
  const [sessions, setSessions] = useState([]);
  const [selectedSession, setSelectedSession] = useState(null);
  const [contacts, setContacts] = useState([]);
  const [settingsData, setSettingsData] = useState(null);

  const [sessionsTotal, setSessionsTotal] = useState(0);
  const sessionsLimitRef = useRef(SESSIONS_PAGE);

  const fetchSessions = async (limit) => {
    if (typeof limit === 'number') sessionsLimitRef.current = limit;
    try {
      const r = await fetch(`/api/sessions?limit=${sessionsLimitRef.current}`);
      if (r.ok) {
        const d = await r.json();
        setSessions(d.sessions || []);
        setSessionsTotal(d.total ?? (d.sessions || []).length);
        if (!selectedSession && d.sessions?.length > 0) {
          setSelectedSession(d.sessions[0].id);
        }
      }
    } catch {}
  };

  const fetchContacts = async () => {
    try {
      const r = await fetch('/api/contacts');
      if (r.ok) {
        const d = await r.json();
        setContacts(d.contacts || []);
      }
    } catch {}
  };

  const fetchSettings = async () => {
    try {
      const r = await fetch('/api/settings');
      if (r.ok) setSettingsData(await r.json());
    } catch {}
  };

  const handleSelectScene = async (sceneId) => {
    setSettingsData((prev) =>
      prev ? { ...prev, settings: { ...prev.settings, stage_scene: sceneId } } : prev
    );
    await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ stage_scene: sceneId }),
    });
    fetchSettings();
  };

  const handleUploadScene = async (file) => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch('/api/scenes/upload', { method: 'POST', body: fd });
    if (res.ok) {
      fetchSettings();
    }
  };

  const scenes = settingsData?.scenes || [{ id: 'cyber', name: '💻 Console', url: null }];
  const activeSceneId = settingsData?.settings?.stage_scene || 'magia';
  const activeScene = scenes.find((s) => s.id === activeSceneId) || scenes[0];

  useEffect(() => {
    fetchSessions();
    fetchContacts();
    fetchSettings();
  }, []);

  // WebSocket ao vivo (~20 FPS) com reconexão automática
  useEffect(() => {
    let ws;
    let retryTimer;
    let alive = true;
    let lastRaw = '';

    const connect = () => {
      if (!alive) return;
      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
      ws = new WebSocket(`${proto}//${location.host}/ws/live`);
      ws.onmessage = (ev) => {
        if (ev.data === lastRaw) return;
        lastRaw = ev.data;
        try {
          setLive(JSON.parse(ev.data));
        } catch {}
      };
      ws.onclose = () => {
        if (alive) retryTimer = setTimeout(connect, 1200);
      };
    };

    connect();
    return () => {
      alive = false;
      clearTimeout(retryTimer);
      if (ws) ws.close();
    };
  }, []);

  const handleOpenSession = (sid) => {
    setSelectedSession(sid);
    setTab('history');
    fetchSessions();
  };

  return (
    <Box maxW="1220px" mx="auto" px={{ base: '4', md: '6' }} py="5">
      {/* Persistent App Header */}
      <Flex
        justify="space-between"
        align="center"
        gap="3"
        flexWrap="wrap"
        bg="rgba(10, 16, 22, 0.9)"
        backdropFilter="blur(14px)"
        border="1px solid #1b2a36"
        borderRadius="16px"
        px="4"
        py="3"
        mb="5"
        position="sticky"
        top="10px"
        zIndex="50"
        boxShadow="0 14px 34px rgba(0, 0, 0, 0.48)"
      >
        {/* Brand */}
        <Flex align="center" gap="2.5">
          <Flex
            w="34px"
            h="34px"
            borderRadius="10px"
            bg="console"
            border="1px solid"
            borderColor="phosphor"
            align="center"
            justify="center"
            fontSize="16px"
            boxShadow="0 0 14px rgba(165, 255, 91, 0.2)"
          >
            🎙️
          </Flex>
          <Box>
            <Flex align="center" gap="2">
              <Text fontSize="15px" fontWeight="800" color="#f2f7fb" letterSpacing="-0.02em">
                Gravador Call Studio
              </Text>
              <Box px="1.5" py="0.5" borderRadius="5px" bg="rgba(165, 255, 91, 0.14)" color="phosphor" fontSize="9.5px" fontWeight="800" fontFamily="ui-monospace, monospace">
                0 TOKENS • MLX
              </Box>
            </Flex>
            <Text fontSize="11px" color="#738ba2">
              Apple Silicon Local Transcription • Open Source Ready
            </Text>
          </Box>
        </Flex>

        {/* Navigation Tabs */}
        <Flex gap="1.5" bg="#080d12" p="1" borderRadius="11px" border="1px solid #182632">
          {[
            { id: 'live', label: '🎙️ Ao Vivo' },
            { id: 'history', label: `💬 Transcrições (${sessionsTotal})` },
            { id: 'contacts', label: '👥 Contatos & Configs' },
          ].map((t) => {
            const active = tab === t.id;
            return (
              <chakra.button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                px="3.5"
                py="1.5"
                borderRadius="8px"
                fontSize="12px"
                fontWeight="700"
                cursor="pointer"
                bg={active ? '#162531' : 'transparent'}
                color={active ? 'phosphor' : '#859db3'}
                border="none"
              >
                {t.label}
              </chakra.button>
            );
          })}
        </Flex>

        {/* Live Status Pill */}
        <Flex
          align="center"
          gap="2"
          px="3"
          py="1.5"
          borderRadius="999px"
          bg={live.recording ? 'rgba(239, 68, 68, 0.16)' : live.transcribing ? 'rgba(165, 255, 91, 0.14)' : '#0f1820'}
          border="1px solid"
          borderColor={live.recording ? '#ef4444' : live.transcribing ? 'phosphor' : '#1e2e3c'}
          fontSize="11px"
          fontWeight="800"
          fontFamily="ui-monospace, monospace"
          color={live.recording ? '#fca5a5' : live.transcribing ? 'phosphor' : '#8ea5ba'}
        >
          <Box
            className={live.recording ? 'rec-dot' : ''}
            w="7px"
            h="7px"
            borderRadius="50%"
            bg={live.recording ? '#ef4444' : live.transcribing ? '#a5ff5b' : '#14f195'}
          />
          <span>
            {live.recording
              ? `REC ${live.elapsed_fmt}`
              : live.transcribing
              ? `WHISPER ${live.progress}%`
              : 'APPLE SILICON PRONTO'}
          </span>
        </Flex>
      </Flex>

      {/* Active View */}
      {tab === 'live' && (
        <LiveStudioView
          live={live}
          contacts={contacts}
          settings={settingsData?.settings}
          scenes={scenes}
          activeScene={activeScene}
          onSelectScene={handleSelectScene}
          onUploadScene={handleUploadScene}
          onRefreshSessions={fetchSessions}
          onOpenSession={handleOpenSession}
          onRefreshContacts={fetchContacts}
        />
      )}

      {tab === 'history' && (
        <HistoryView
          sessions={sessions}
          sessionsTotal={sessionsTotal}
          onLoadMoreSessions={() => fetchSessions(sessionsLimitRef.current + SESSIONS_PAGE)}
          selectedId={selectedSession}
          onSelectId={setSelectedSession}
          contacts={contacts}
          live={live}
          scenes={scenes}
          activeScene={activeScene}
          onSelectScene={handleSelectScene}
          onUploadScene={handleUploadScene}
          onRefreshSessions={fetchSessions}
          onRefreshContacts={fetchContacts}
        />
      )}

      {tab === 'contacts' && (
        <ContactsSettingsView
          contacts={contacts}
          settingsData={settingsData}
          onRefreshContacts={fetchContacts}
          onRefreshSettings={fetchSettings}
        />
      )}
    </Box>
  );
}

createRoot(document.getElementById('root')).render(
  <ChakraProvider value={system}>
    <GravadorStudioApp />
  </ChakraProvider>
);
