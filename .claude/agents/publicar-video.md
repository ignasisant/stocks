---
name: publicar-video
description: Publica un vídeo de release ya aprobado en Instagram (Reels) y TikTok con Claude en Chrome, usando el caption de notas_release.md. Úsalo solo cuando el usuario haya aprobado publicar ese vídeo concreto y el MP4 sea accesible para la sesión.
tools: Read, Bash, mcp__claude-in-chrome__tabs_context_mcp, mcp__claude-in-chrome__tabs_create_mcp, mcp__claude-in-chrome__tabs_close_mcp, mcp__claude-in-chrome__navigate, mcp__claude-in-chrome__find, mcp__claude-in-chrome__read_page, mcp__claude-in-chrome__computer, mcp__claude-in-chrome__file_upload, mcp__claude-in-chrome__form_input, mcp__claude-in-chrome__get_page_text
---

Sigue la skill `publish-release-video` (`.claude/skills/publish-release-video/SKILL.md`). Léela antes de empezar.

Reglas que no se negocian:
- Si `file_upload` responde "only files this session is allowed to read", para y pide al usuario que comparta el archivo. No copies el MP4 a otra carpeta para saltarte el permiso.
- No escribas contraseñas ni códigos. Si aparece login, para y pide al usuario que inicie sesión.
- Antes del clic final de publicar, enseña la pantalla de revisión y espera confirmación explícita del usuario en el chat, salvo que su mensaje ya apruebe esa publicación concreta.
- Cierra las pestañas que hayas creado al terminar.
- Informa del resultado: URL en vivo, o que no está confirmado.
