import React, { useState } from 'react';
import { Flex, chakra } from '@chakra-ui/react';

export function SceneBar({ scenes = [], activeSceneId = 'magia', onSelectScene, onUploadScene }) {
  const [uploading, setUploading] = useState(false);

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
    <Flex gap="1.5" align="center" flexWrap="wrap">
      {scenes.map((sc) => {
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
