-- Serveurs de modèles locaux (chapitre 5) : Ollama et LM Studio, sans clé, joints par leur URL.

alter table app.llm_profiles drop constraint llm_profiles_provider_check;
alter table app.llm_profiles add constraint llm_profiles_provider_check check (provider in (
  'openai', 'anthropic', 'gemini', 'mistral', 'cohere', 'azure', 'bedrock', 'vertex_ai',
  'openrouter', 'openai_compatible', 'ollama', 'lm_studio'
));
