alter table voice_clips add column loudness_lufs double precision;

grant update (loudness_lufs) on voice_clips to app_worker;
