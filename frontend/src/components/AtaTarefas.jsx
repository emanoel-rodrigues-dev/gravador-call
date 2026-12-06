import React, { useState } from 'react';
import { Box, Flex, Text, chakra } from '@chakra-ui/react';

const STATUS = {
  sugerida: { label: 'Sugestão', color: '#ffd27a', bg: '#2a2312' },
  confirmada: { label: 'Confirmada', color: '#7dffb0', bg: '#10291b' },
  descartada: { label: 'Descartada', color: '#8a9bab', bg: '#18222b' },
};

function minutoParaSegundos(minuto) {
  const partes = String(minuto || '').split(':').map((p) => Number(p));
  if (partes.length < 2 || partes.some((p) => Number.isNaN(p))) return null;
  return partes.reduce((total, p) => total * 60 + p, 0);
}

function Botao({ children, onClick, disabled, variant = 'neutro', ...rest }) {
  const estilos = {
    principal: { bg: 'phosphor', color: '#071a0e', border: 'none' },
    neutro: { bg: '#12202b', color: '#c7daec', border: '1px solid #223545' },
    perigo: { bg: '#12202b', color: '#ff9b9b', border: '1px solid #4a2a2a' },
  }[variant];
  return (
    <chakra.button
      type="button"
      onClick={onClick}
      disabled={disabled}
      px="3"
      py="1.5"
      minH="32px"
      borderRadius="8px"
      fontSize="12px"
      fontWeight="700"
      cursor={disabled ? 'wait' : 'pointer'}
      opacity={disabled ? 0.6 : 1}
      _focusVisible={{ outline: '2px solid', outlineColor: 'phosphor', outlineOffset: '2px' }}
      {...estilos}
      {...rest}
    >
      {children}
    </chakra.button>
  );
}

function Campo({ id, label, value, onChange, placeholder }) {
  return (
    <Box flex="1" minW="160px">
      <chakra.label htmlFor={id} display="block" fontSize="11px" fontWeight="700" color="#9ab1c7" mb="1">
        {label}
      </chakra.label>
      <chakra.input
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        w="100%"
        px="2.5"
        py="1.5"
        borderRadius="8px"
        bg="#101b24"
        color="#eef5fb"
        border="1px solid #2c4356"
        fontSize="12.5px"
        _focusVisible={{ borderColor: 'phosphor', outline: 'none' }}
      />
    </Box>
  );
}

function TarefaItem({ tarefa, busy, onAcao, onSeek }) {
  const [editando, setEditando] = useState(false);
  const [form, setForm] = useState({ descricao: '', responsavel: '', prazo: '' });
  const status = STATUS[tarefa.status] || STATUS.sugerida;
  const segundos = minutoParaSegundos(tarefa.minuto);
  const descartada = tarefa.status === 'descartada';

  const abrirCorrecao = () => {
    setForm({ descricao: tarefa.descricao, responsavel: tarefa.responsavel, prazo: tarefa.prazo });
    setEditando(true);
  };

  const salvarCorrecao = async (e) => {
    e.preventDefault();
    if (!form.descricao.trim()) return;
    const ok = await onAcao(tarefa.id, { acao: 'confirmar', ...form });
    if (ok) setEditando(false);
  };

  return (
    <Box as="li" listStyleType="none" p="3" borderRadius="12px" bg="#0d161e" border="1px solid #1d2c39" opacity={descartada ? 0.6 : 1}>
      <Flex gap="2" align="flex-start" justify="space-between" flexWrap="wrap">
        <Box flex="1" minW="220px">
          <Flex gap="2" align="center" flexWrap="wrap" mb="1">
            <Text as="span" fontSize="10.5px" fontWeight="800" px="2" py="0.5" borderRadius="999px" color={status.color} bg={status.bg}>
              {status.label}
            </Text>
            <Text as="span" fontSize="13.5px" fontWeight="700" color="#eef5fb" textDecoration={descartada ? 'line-through' : 'none'}>
              {tarefa.descricao}
            </Text>
          </Flex>
          <Text fontSize="12px" color="#9ab1c7">
            Responsável: <Text as="span" color={tarefa.responsavel === 'não identificado' ? '#ffd27a' : '#dce9f5'}>{tarefa.responsavel}</Text>
            {' · '}Prazo: <Text as="span" color="#dce9f5">{tarefa.prazo}</Text>
            {tarefa.sugerido && (
              <Text as="span" color="#7890a6">{' · '}corrigida por você</Text>
            )}
          </Text>
          {tarefa.trecho && (
            <Flex gap="2" align="flex-start" mt="1.5">
              {segundos !== null ? (
                <chakra.button
                  type="button"
                  onClick={() => onSeek(segundos)}
                  title="Tocar o áudio neste ponto"
                  aria-label={`Tocar o áudio em ${tarefa.minuto}`}
                  flexShrink="0"
                  px="1.5"
                  borderRadius="6px"
                  fontSize="11px"
                  fontWeight="700"
                  fontFamily="ui-monospace, monospace"
                  color="phosphor"
                  bg="transparent"
                  border="1px solid #24483a"
                  cursor="pointer"
                  _focusVisible={{ outline: '2px solid', outlineColor: 'phosphor' }}
                >
                  ▶ {tarefa.minuto}
                </chakra.button>
              ) : (
                tarefa.minuto && (
                  <Text as="span" fontSize="11px" fontFamily="ui-monospace, monospace" color="#7890a6">
                    {tarefa.minuto}
                  </Text>
                )
              )}
              <Box>
                <Text fontSize="12px" fontStyle="italic" color="#b9cadb">“{tarefa.trecho}”</Text>
                {!tarefa.trecho_ok && (
                  <Text fontSize="11px" color="#ffb36b" mt="0.5">
                    ⚠ Trecho não encontrado na transcrição perto deste minuto. Confira no áudio antes de confirmar.
                  </Text>
                )}
              </Box>
            </Flex>
          )}
        </Box>

        {!editando && (
          <Flex gap="1.5" flexWrap="wrap">
            {tarefa.status === 'sugerida' ? (
              <>
                <Botao variant="principal" disabled={busy} onClick={() => onAcao(tarefa.id, { acao: 'confirmar' })}>
                  Confirmar
                </Botao>
                <Botao disabled={busy} onClick={abrirCorrecao}>Corrigir</Botao>
                <Botao variant="perigo" disabled={busy} onClick={() => onAcao(tarefa.id, { acao: 'descartar' })}>
                  Descartar
                </Botao>
              </>
            ) : (
              <Botao disabled={busy} onClick={() => onAcao(tarefa.id, { acao: 'reabrir' })}>
                Desfazer
              </Botao>
            )}
          </Flex>
        )}
      </Flex>

      {editando && (
        <chakra.form onSubmit={salvarCorrecao} mt="3" pt="3" borderTop="1px solid #1d2c39">
          <Flex gap="2" flexWrap="wrap">
            <Campo id={`t${tarefa.id}-descricao`} label="Tarefa" value={form.descricao} onChange={(v) => setForm((f) => ({ ...f, descricao: v }))} />
            <Campo
              id={`t${tarefa.id}-responsavel`}
              label="Responsável"
              value={form.responsavel}
              onChange={(v) => setForm((f) => ({ ...f, responsavel: v }))}
              placeholder="não identificado"
            />
            <Campo id={`t${tarefa.id}-prazo`} label="Prazo" value={form.prazo} onChange={(v) => setForm((f) => ({ ...f, prazo: v }))} placeholder="sem prazo" />
          </Flex>
          <Flex gap="1.5" mt="2.5">
            <Botao variant="principal" type="submit" disabled={busy || !form.descricao.trim()}>
              Salvar e confirmar
            </Botao>
            <Botao disabled={busy} onClick={() => setEditando(false)}>Cancelar</Botao>
          </Flex>
        </chakra.form>
      )}
    </Box>
  );
}

export function AtaTarefas({ sessionId, tarefas, onChange, onSeek }) {
  const [busyId, setBusyId] = useState(null);
  const [erro, setErro] = useState('');

  const pendentes = tarefas.filter((t) => t.status === 'sugerida').length;
  const confirmadas = tarefas.filter((t) => t.status === 'confirmada').length;
  const descartadas = tarefas.filter((t) => t.status === 'descartada').length;

  const handleAcao = async (id, corpo) => {
    setBusyId(id);
    setErro('');
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/ata/tarefas/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(corpo),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        onChange(data.tarefas);
        return true;
      }
      setErro(data.detail || 'Não foi possível salvar a tarefa.');
    } catch {
      setErro('Sem conexão com o servidor local.');
    } finally {
      setBusyId(null);
    }
    return false;
  };

  return (
    <Box as="section" aria-labelledby="ata-tarefas-titulo" p="4" borderRadius="16px" bg="#0a1218" border="1px solid #223545">
      <Flex justify="space-between" align="baseline" gap="2" flexWrap="wrap" mb="1">
        <Text as="h3" id="ata-tarefas-titulo" fontSize="14px" fontWeight="800" color="#f2f7fb">
          Tarefas a confirmar {pendentes > 0 && <Text as="span" color="#ffd27a">({pendentes})</Text>}
        </Text>
        {tarefas.length > 0 && (
          <Text fontSize="11.5px" color="#7890a6">
            {confirmadas} confirmada{confirmadas === 1 ? '' : 's'} · {descartadas} descartada{descartadas === 1 ? '' : 's'}
          </Text>
        )}
      </Flex>
      <Text fontSize="11.5px" color="#7890a6" mb="3">
        Sugestões do Claude a partir da transcrição. Nada sai daqui antes de você confirmar; a ata em .md é atualizada a cada ação.
      </Text>

      {tarefas.length === 0 ? (
        <Text fontSize="12.5px" color="#9ab1c7">O Claude não sugeriu tarefas nesta reunião.</Text>
      ) : (
        <Flex as="ul" direction="column" gap="2" m="0" p="0">
          {tarefas.map((t) => (
            <TarefaItem key={t.id} tarefa={t} busy={busyId === t.id} onAcao={handleAcao} onSeek={onSeek} />
          ))}
        </Flex>
      )}

      {erro && (
        <Text role="alert" mt="2" fontSize="11.5px" fontWeight="600" color="#ff8a8a">
          ⚠ {erro}
        </Text>
      )}
    </Box>
  );
}
