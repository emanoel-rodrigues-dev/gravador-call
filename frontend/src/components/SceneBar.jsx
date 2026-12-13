import React, { useState } from 'react';
import { Flex, chakra } from '@chakra-ui/react';

export function SceneBar({ scenes = [], activeSceneId = 'magia', onSelectScene, onUploadScene }) {
  const [uploading, setUploading] = useState(false);
  const groups = [];
  scenes.forEach((sc) => {
    const g = sc.group || 'Fundos';
    if (!groups.includes(g)) groups.push(g);
  });
  const activeGroup = scenes.find((sc) => sc.id === activeSceneId)?.group || groups[0];
  const [chosenGroup, setChosenGroup] = useState(null);
  const currentGroup = groups.includes(chosenGroup) ? chosenGroup : activeGroup;
  const visibleScenes = scenes.filter((sc) => (sc.group || 'Fundos') === currentGroup);

  const handleFile = async (e) => {
    const file = e.target.files?.[0];
    if (!file || !onUploadScene) return;
    setUploading(true);
    try {
      await onUploadScene(file);
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  return (
    <Flex gap="1.5" align="flex-start" alignContent="flex-start" flexWrap="wrap" minH="100px">
      {groups.length > 1 && (
        <Flex gap="1" align="center" flexWrap="wrap" w="100%" mb="0.5">
          {groups.map((g) => {
            const on = g === currentGroup;
            return (
              <chakra.button
                key={g}
                type="button"
                onClick={() => setChosenGroup(g)}
                px="2.5"
                py="0.5"
                borderRadius="6px"
                fontSize="10px"
                fontWeight="800"
                letterSpacing="0.04em"
                textTransform="uppercase"
                cursor="pointer"
                bg={on ? 'rgba(8, 14, 20, 0.86)' : 'rgba(8, 14, 20, 0.5)'}
                color={on ? '#e6f0ff' : '#8aa0b6'}
                border="1px solid"
                borderColor={on ? 'rgba(165, 255, 91, 0.55)' : 'rgba(148, 163, 184, 0.2)'}
                backdropFilter="blur(6px)"
              >
                {g}
              </chakra.button>
            );
          })}
        </Flex>
      )}
      {visibleScenes.map((sc) => {
        const active = sc.id === activeSceneId;
        return (
          <chakra.button
            key={sc.id}
            type="button"
            onClick={() => onSelectScene && onSelectScene(sc.id)}
            px="2.5"
            py="1"
            borderRadius="999px"
            fontSize="10.5px"
            fontWeight="700"
            cursor="pointer"
            bg={active ? 'rgba(165, 255, 91, 0.22)' : 'rgba(8, 14, 20, 0.72)'}
            color={active ? 'phosphor' : '#a8bfd4'}
            border="1px solid"
            borderColor={active ? 'phosphor' : 'rgba(148, 163, 184, 0.26)'}
            backdropFilter="blur(6px)"
          >
            {sc.name}
          </chakra.button>
        );
      })}
      <chakra.label
        px="2.5"
        py="1"
        borderRadius="999px"
        fontSize="10.5px"
        fontWeight="700"
        cursor="pointer"
        bg="rgba(192, 132, 252, 0.16)"
        color="#e9d5ff"
        border="1px solid rgba(192, 132, 252, 0.45)"
        backdropFilter="blur(6px)"
        title="Envie qualquer wallpaper (Harry Potter, estúdio, anime, escritório...)"
      >
        {uploading ? '⏳ Subindo...' : '📤 Subir Fundo'}
        <input type="file" accept="image/*" style={{ display: 'none' }} onChange={handleFile} />
      </chakra.label>
    </Flex>
  );
}
