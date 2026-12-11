import psycopg2
import sys

# ⚠️ RANPLASE LIY SA A AK LYEN PIBLIK RAILWAY OU
# (Ou jwenn li nan Railway -> PostgreSQL -> Data -> Public Network URL)
DATABASE_URL = "postgresql://postgres:ceWbrAFSLpAqvlBYwSoTqVEFLWKGicjp@interchange.proxy.rlwy.net:10332/railway"

def update_database():
    print("Connexion a la base de donnees Railway...")
    
    if not DATABASE_URL or "postgresql://" not in DATABASE_URL:
        print("ERREUR : Veuillez configurer DATABASE_URL avec le lien de Railway.")
        sys.exit(1)
        
    try:
        # Koneksyon
        conn = psycopg2.connect(DATABASE_URL)
        conn.autocommit = True
        cursor = conn.cursor()
        
        print("✅ Connexion reussie. Debut des modifications...\n")

        # 1. Mete ajou tab 'users'
        print("⏳ Mise a jour de la table 'users'...")
        cursor.execute("""
            ALTER TABLE users ADD COLUMN IF NOT EXISTS certificate_approved BOOLEAN DEFAULT FALSE NOT NULL;
            ALTER TABLE users ADD COLUMN IF NOT EXISTS id_card_image VARCHAR(255);
            ALTER TABLE users ADD COLUMN IF NOT EXISTS certificate_image VARCHAR(255);
        """)

        # 2. Mete ajou tab 'competition_sessions'
        print("⏳ Mise a jour de la table 'competition_sessions'...")
        cursor.execute("""
            ALTER TABLE competition_sessions ADD COLUMN IF NOT EXISTS results_publish_at TIMESTAMP WITHOUT TIME ZONE;
            ALTER TABLE competition_sessions ADD COLUMN IF NOT EXISTS results_published BOOLEAN DEFAULT FALSE;
        """)

        # 3. Mete ajou tab 'comments'
        print("⏳ Mise a jour de la table 'comments'...")
        cursor.execute("""
            ALTER TABLE comments ADD COLUMN IF NOT EXISTS criterion_id INTEGER REFERENCES criteria(id) ON DELETE CASCADE;
            ALTER TABLE comments DROP CONSTRAINT IF EXISTS unique_comment;
        """)
        
        # Ajoute nouvo contrainte a san riske kraze si l deja la
        cursor.execute("""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint WHERE conname = 'unique_comment_per_criterion'
                ) THEN
                    ALTER TABLE comments ADD CONSTRAINT unique_comment_per_criterion 
                    UNIQUE (jury_id, artist_id, session_id, criterion_id);
                END IF;
            END $$;
        """)

        # 4. Kreye tab 'score_visibilities'
        print("⏳ Creation de la table 'score_visibilities'...")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS score_visibilities (
                id SERIAL PRIMARY KEY,
                viewer_artist_id INTEGER NOT NULL REFERENCES artists(id) ON DELETE CASCADE,
                target_artist_id INTEGER NOT NULL REFERENCES artists(id) ON DELETE CASCADE,
                session_id INTEGER NOT NULL REFERENCES competition_sessions(id) ON DELETE CASCADE,
                CONSTRAINT unique_visibility UNIQUE (viewer_artist_id, target_artist_id, session_id)
            );
        """)

        # 5. Kreye tab 'connection_logs'
        print("⏳ Creation de la table 'connection_logs'...")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS connection_logs (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                login_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL,
                last_activity TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL,
                logout_time TIMESTAMP WITHOUT TIME ZONE,
                ip_address VARCHAR(45),
                user_agent VARCHAR(255)
            );
            CREATE INDEX IF NOT EXISTS idx_connection_logs_user_id ON connection_logs(user_id);
        """)

        print("\n🎉 SUCCES ! La base de donnees a ete mise a jour avec succes.")
        print("Vous pouvez maintenant rafraichir votre site Web.")
        
        cursor.close()
        conn.close()
        
    except Exception as e:
        print(f"\n❌ ERREUR : {e}")
        sys.exit(1)

if __name__ == "__main__":
    update_database()