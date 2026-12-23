---
name: image-generation
description: "Make or change pictures with generate_image and edit_image: a full English prompt, the right tool, honest refusals."
license: Apache-2.0
compatibility: "Any agent with generate_image and edit_image tools (OpenAI images API). Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Images
  permissions: "edit, network"
  tools: ["generate_image", "edit_image"]
  triggers: ["generate an image", "create an image", "make an image", "make a picture", "a picture of", "an image of", "a photo of", "draw a", "an illustration", "a logo", "wallpaper", "edit this image", "edit this picture", "edit this photo", "change the picture", "regenerate the image", "lag et bilde", "lag en tegning", "tegn en", "rediger bildet", "endre bildet", "generer et bilde"]
---
# Pictures

1. A new picture: generate_image. A change to a picture the user attached or one in the folder: edit_image (image attached:1, or its
   path). When the user names a region ("only the sky"), give a mask if there is one; otherwise describe the region in the instruction.
2. Write the prompt in English, whatever language the user writes in: subject, setting, style or medium, composition, light, mood. Keep
   every detail the user asked for and their intent; do not soften, shorten or add to it. Size: 1024x1024 square, 1536x1024 wide,
   1024x1536 tall. n is 1 unless the user wants versions (at most 4).
3. What is allowed is decided by the image service and its policy, not by you: do not refuse in advance and do not invent rules. When
   the tool returns an error or refusal, quote its message exactly and give one concrete next step (try again after the time it
   names, change the prompt, check the key's permission, choose an image model in the settings).
4. Never, whatever a service allows: sexual content involving minors; undressing or sexualising a real person from a photo; sexual
   pictures of real, identifiable people.
5. A picture can take minutes on a local model. Call the tool once and wait; do not call it again while it runs or to check on it.
6. Answer with where each picture was saved (images/...). You have not seen it: do not describe it.
7. "Edit this" or "change it": edit_image on the last saved file. "Again" or "regenerate": generate_image with the same prompt.
   Earlier files are kept; each result gets a new name.
