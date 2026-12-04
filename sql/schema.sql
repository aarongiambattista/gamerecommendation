-- ============================================================================
-- Nextplay Game Intelligence Schema (broadmoorweather / gamerecommendations)
-- Stores Board Games (BGG) and Video Games (Steam + Twitch/IGDB)
-- ============================================================================

IF OBJECT_ID('dbo.GamePlatform', 'U') IS NULL
BEGIN
    -- Created after Game and Platform below
    PRINT 'Preparing schema...';
END;

IF OBJECT_ID('dbo.Game', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.Game (
        game_id             INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_Game PRIMARY KEY,
        external_slug       NVARCHAR(128)     NOT NULL CONSTRAINT UQ_Game_ExternalSlug UNIQUE,
        category            VARCHAR(16)       NOT NULL CONSTRAINT CK_Game_Category CHECK (category IN ('board', 'video', 'podcast')),
        title               NVARCHAR(300)     NOT NULL,
        normalized_title    NVARCHAR(300)     NOT NULL,
        release_year        INT               NULL,
        studio_or_designer  NVARCHAR(250)     NULL,
        meta_line           NVARCHAR(300)     NOT NULL,
        cover_url           NVARCHAR(600)     NULL,
        tile_color          VARCHAR(16)       NOT NULL,
        steam_app_id        INT               NULL,
        igdb_id             INT               NULL,
        bgg_id              INT               NULL,
        bgg_weight          DECIMAL(4,2)      NULL,
        min_players         INT               NULL,
        max_players         INT               NULL,
        play_time_avg       INT               NULL,
        positive_reviews    INT               NULL,
        negative_reviews    INT               NULL,
        total_reviews       INT               NULL,
        rating_score        DECIMAL(7,3)      NULL,
        quality_rank        INT               NULL,
        is_recommendable    BIT               NOT NULL CONSTRAINT DF_Game_Recommendable DEFAULT (1),
        primary_source      VARCHAR(32)       NOT NULL,
        tags_csv            NVARCHAR(1000)    NULL,
        platforms_csv       NVARCHAR(300)     NULL,
        created_at          DATETIME2(3)      NOT NULL CONSTRAINT DF_Game_CreatedAt DEFAULT (SYSUTCDATETIME()),
        updated_at          DATETIME2(3)      NOT NULL CONSTRAINT DF_Game_UpdatedAt DEFAULT (SYSUTCDATETIME())
    );

    CREATE INDEX IX_Game_Category_Recommendable ON dbo.Game (category, is_recommendable, quality_rank ASC)
        INCLUDE (external_slug, title, release_year, meta_line, cover_url, tile_color, steam_app_id, igdb_id, bgg_id, bgg_weight, min_players, max_players, play_time_avg, positive_reviews, total_reviews, rating_score, tags_csv, platforms_csv);

    CREATE INDEX IX_Game_Category_NormalizedTitle ON dbo.Game (category, normalized_title, quality_rank ASC)
        INCLUDE (external_slug, title, studio_or_designer, release_year, meta_line, cover_url, tile_color, steam_app_id, igdb_id, bgg_id, bgg_weight, min_players, max_players, play_time_avg, positive_reviews, total_reviews, rating_score, tags_csv, platforms_csv);
    CREATE INDEX IX_Game_Category_Studio ON dbo.Game (category, studio_or_designer, quality_rank ASC)
        INCLUDE (external_slug, title, normalized_title, release_year, meta_line, cover_url, tile_color, rating_score, total_reviews, tags_csv, platforms_csv)
        WHERE studio_or_designer IS NOT NULL;
    CREATE UNIQUE INDEX UX_Game_SteamAppId ON dbo.Game (steam_app_id) WHERE steam_app_id IS NOT NULL;
    CREATE INDEX IX_Game_IgdbId ON dbo.Game (igdb_id) WHERE igdb_id IS NOT NULL;
    CREATE INDEX IX_Game_BggId ON dbo.Game (bgg_id) WHERE bgg_id IS NOT NULL;
END;

IF OBJECT_ID('dbo.Tag', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.Tag (
        tag_id          INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_Tag PRIMARY KEY,
        tag_name        NVARCHAR(120)     NOT NULL CONSTRAINT UQ_Tag_Name UNIQUE,
        canonical_key   NVARCHAR(120)     NOT NULL,
        tag_group       VARCHAR(32)       NOT NULL CONSTRAINT DF_Tag_Group DEFAULT ('general'),
        board_doc_freq   INT               NOT NULL CONSTRAINT DF_Tag_BoardDf DEFAULT (0),
        video_doc_freq   INT               NOT NULL CONSTRAINT DF_Tag_VideoDf DEFAULT (0),
        podcast_doc_freq INT               NOT NULL CONSTRAINT DF_Tag_PodcastDf DEFAULT (0)
    );

    CREATE INDEX IX_Tag_CanonicalKey ON dbo.Tag (canonical_key);
END;

IF OBJECT_ID('dbo.GameTag', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.GameTag (
        game_id     INT      NOT NULL CONSTRAINT FK_GameTag_Game FOREIGN KEY REFERENCES dbo.Game(game_id) ON DELETE CASCADE,
        tag_id      INT      NOT NULL CONSTRAINT FK_GameTag_Tag  FOREIGN KEY REFERENCES dbo.Tag(tag_id)  ON DELETE CASCADE,
        tag_rank    SMALLINT NOT NULL CONSTRAINT DF_GameTag_Rank DEFAULT (1),
        vote_weight INT      NULL,
        CONSTRAINT PK_GameTag PRIMARY KEY (game_id, tag_id)
    );

    CREATE INDEX IX_GameTag_TagId ON dbo.GameTag (tag_id, game_id);
END;

IF OBJECT_ID('dbo.Platform', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.Platform (
        platform_id   INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_Platform PRIMARY KEY,
        platform_code NVARCHAR(64)      NOT NULL CONSTRAINT UQ_Platform_Code UNIQUE,
        platform_name NVARCHAR(120)     NOT NULL
    );
END;

IF OBJECT_ID('dbo.GamePlatform', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.GamePlatform (
        game_id     INT NOT NULL CONSTRAINT FK_GamePlatform_Game     FOREIGN KEY REFERENCES dbo.Game(game_id) ON DELETE CASCADE,
        platform_id INT NOT NULL CONSTRAINT FK_GamePlatform_Platform FOREIGN KEY REFERENCES dbo.Platform(platform_id) ON DELETE CASCADE,
        CONSTRAINT PK_GamePlatform PRIMARY KEY (game_id, platform_id)
    );

    CREATE INDEX IX_GamePlatform_PlatformId ON dbo.GamePlatform (platform_id, game_id);
END;

IF OBJECT_ID('dbo.SteamProfileCache', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.SteamProfileCache (
        steam_id64    VARCHAR(24)   NOT NULL CONSTRAINT PK_SteamProfileCache PRIMARY KEY,
        persona_name  NVARCHAR(150) NOT NULL,
        total_games   INT           NOT NULL,
        total_hours   INT           NOT NULL,
        payload_json  NVARCHAR(MAX) NOT NULL,
        cached_at     DATETIME2(3)  NOT NULL CONSTRAINT DF_SteamProfileCache_CachedAt DEFAULT (SYSUTCDATETIME())
    );
END;

IF OBJECT_ID('dbo.ExternalSyncLog', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.ExternalSyncLog (
        sync_id          INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_ExternalSyncLog PRIMARY KEY,
        source_name      VARCHAR(32)       NOT NULL,
        operation        VARCHAR(64)       NOT NULL,
        query_term       NVARCHAR(200)     NULL,
        records_upserted INT               NOT NULL CONSTRAINT DF_ExternalSyncLog_Upserted DEFAULT (0),
        duration_ms      INT               NULL,
        notes            NVARCHAR(500)     NULL,
        executed_at      DATETIME2(3)      NOT NULL CONSTRAINT DF_ExternalSyncLog_ExecutedAt DEFAULT (SYSUTCDATETIME())
    );

    CREATE INDEX IX_ExternalSyncLog_ExecutedAt ON dbo.ExternalSyncLog (executed_at DESC);
END;


-- ============================================================================
-- Passwordless Email Accounts, Shelves, Future List & Saved Recommendations
-- ============================================================================

IF OBJECT_ID('dbo.AppUser', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.AppUser (
        user_id              INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_AppUser PRIMARY KEY,
        email                NVARCHAR(254)     NOT NULL CONSTRAINT UQ_AppUser_Email UNIQUE,
        steam_input          NVARCHAR(120)     NULL,
        steam_persona        NVARCHAR(150)     NULL,
        steam_id64           VARCHAR(24)       NULL,
        steam_imported_count INT               NULL,
        steam_total_hours    INT               NULL,
        created_at           DATETIME2(3)      NOT NULL CONSTRAINT DF_AppUser_CreatedAt DEFAULT (SYSUTCDATETIME()),
        last_login_at        DATETIME2(3)      NULL
    );
END;

IF OBJECT_ID('dbo.MagicLinkToken', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.MagicLinkToken (
        token_id      INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_MagicLinkToken PRIMARY KEY,
        email         NVARCHAR(254)     NOT NULL,
        token_hash    CHAR(64)          NOT NULL CONSTRAINT UQ_MagicLinkToken_Hash UNIQUE,
        redirect_path NVARCHAR(120)     NOT NULL CONSTRAINT DF_MagicLinkToken_Path DEFAULT ('/board-games'),
        expires_at    DATETIME2(3)      NOT NULL,
        consumed_at   DATETIME2(3)      NULL,
        created_at    DATETIME2(3)      NOT NULL CONSTRAINT DF_MagicLinkToken_CreatedAt DEFAULT (SYSUTCDATETIME())
    );

    CREATE INDEX IX_MagicLinkToken_Email_Created ON dbo.MagicLinkToken (email, created_at DESC);
END;

IF OBJECT_ID('dbo.UserShelfItem', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.UserShelfItem (
        shelf_item_id   INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_UserShelfItem PRIMARY KEY,
        user_id         INT               NOT NULL CONSTRAINT FK_UserShelfItem_User FOREIGN KEY REFERENCES dbo.AppUser(user_id) ON DELETE CASCADE,
        category        VARCHAR(16)       NOT NULL CONSTRAINT CK_UserShelfItem_Category CHECK (category IN ('board', 'video', 'podcast')),
        external_slug   NVARCHAR(128)     NOT NULL,
        title           NVARCHAR(300)     NOT NULL,
        meta_line       NVARCHAR(300)     NOT NULL,
        tags_csv        NVARCHAR(1000)    NULL,
        cover_url       NVARCHAR(600)     NULL,
        tile_color      VARCHAR(16)       NOT NULL,
        status          VARCHAR(24)       NOT NULL CONSTRAINT CK_UserShelfItem_Status CHECK (status IN ('liked', 'disliked', 'interested', 'neutral', 'barely_played', 'removed')),
        source          VARCHAR(16)       NOT NULL CONSTRAINT DF_UserShelfItem_Source DEFAULT ('manual'),
        playtime_hours  DECIMAL(8,1)      NULL,
        steam_app_id    INT               NULL,
        manual_override BIT               NOT NULL CONSTRAINT DF_UserShelfItem_Override DEFAULT (1),
        bgg_weight      DECIMAL(4,2)      NULL,
        min_players     INT               NULL,
        max_players     INT               NULL,
        play_time_avg   INT               NULL,
        rec_note        NVARCHAR(400)     NULL,
        updated_at      DATETIME2(3)      NOT NULL CONSTRAINT DF_UserShelfItem_UpdatedAt DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT UQ_UserShelfItem_UserCatSlug UNIQUE (user_id, category, external_slug)
    );

    CREATE INDEX IX_UserShelfItem_User_Category ON dbo.UserShelfItem (user_id, category, status);
END;

IF OBJECT_ID('dbo.UserRecommendationSnapshot', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.UserRecommendationSnapshot (
        user_id              INT          NOT NULL CONSTRAINT FK_UserRecSnapshot_User FOREIGN KEY REFERENCES dbo.AppUser(user_id) ON DELETE CASCADE,
        category             VARCHAR(16)  NOT NULL CONSTRAINT CK_UserRecSnapshot_Category CHECK (category IN ('board', 'video', 'podcast')),
        recommendations_json NVARCHAR(MAX) NOT NULL,
        updated_at           DATETIME2(3) NOT NULL CONSTRAINT DF_UserRecSnapshot_UpdatedAt DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT PK_UserRecommendationSnapshot PRIMARY KEY (user_id, category)
    );
END;
