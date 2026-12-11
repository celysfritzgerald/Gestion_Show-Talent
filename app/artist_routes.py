from flask import Blueprint, render_template, abort, session, flash, redirect, url_for, current_app, request
from app import db
from app.models import User, Artist, Score, Comment, CompetitionSession, Criterion, ScoreVisibility
from app.permissions import artist_required
from sqlalchemy import func

artist_bp = Blueprint('artist', __name__, url_prefix='/artist')

@artist_bp.route('/')
@artist_required
def dashboard():
    try:
        user = User.query.get(session['user_id'])
        artist = user.artist_profile
        
        sessions = CompetitionSession.query.order_by(CompetitionSession.number).all()
        session_scores = {}
        
        for session_obj in sessions:
            # Verification : soit termine, soit publie par l'admin
            is_published = (session_obj.status == 'COMPLETED') or session_obj.results_published
            
            if not is_published:
                session_scores[session_obj.number] = {'locked': True, 'session_id': session_obj.id}
                continue

            scores = Score.query.filter_by(artist_id=artist.id, session_id=session_obj.id).all()
            if scores:
                total = sum(s.score for s in scores)
                session_scores[session_obj.number] = {
                    'total': round(total, 1), 'scores': scores,
                    'max_score': 100, 'complete': len(scores) == 10,
                    'session_id': session_obj.id
                }
        
        # On prend les commentaires si le statut est COMPLETED ou si c'est publie
        comments = Comment.query.join(CompetitionSession).filter(
            Comment.artist_id == artist.id, 
            db.or_(CompetitionSession.status == 'COMPLETED', CompetitionSession.results_published == True)
        ).order_by(Comment.created_at.desc()).all()
        
        ranking = []
        all_artists = Artist.query.filter_by(competition_status='ACTIVE').all()
        
        # Seulement les sessions terminees ou publiees pour le classement
        published_sessions = [s for s in sessions if s.status == 'COMPLETED' or s.results_published]
        
        for other_artist in all_artists:
            total_points = 0
            for session_obj in published_sessions:
                scores = Score.query.filter_by(artist_id=other_artist.id, session_id=session_obj.id).all()
                if scores and len(scores) == 10:
                    total_points += sum(s.score for s in scores)
            if total_points > 0:
                ranking.append({'artist': other_artist, 'total': round(total_points, 1)})
        
        ranking.sort(key=lambda x: x['total'], reverse=True)
        artist_rank = next((i + 1 for i, item in enumerate(ranking) if item['artist'].id == artist.id), None)
                
        criteria = Criterion.query.order_by(Criterion.id).all()
        
        # Verification de la visibilité pour le bouton "Voir les notes"
        has_visibility = False
        if published_sessions:
            last_session = published_sessions[-1]
            perm = ScoreVisibility.query.filter_by(viewer_artist_id=artist.id, session_id=last_session.id).first()
            if perm:
                has_visibility = True
        
        return render_template('artist/dashboard.html', 
                               artist=artist, sessions=sessions, 
                               session_scores=session_scores, comments=comments, 
                               ranking=ranking, criteria=criteria, 
                               artist_rank=artist_rank, 
                               has_visibility=has_visibility)
                             
    except Exception as e:
        current_app.logger.error(f"Erreur dashboard artiste: {e}")
        flash('Erreur lors du chargement du dashboard.', 'danger')
        return redirect(url_for('auth.login'))


@artist_bp.route('/scores/<int:session_id>')
@artist_required
def scores_detail(session_id):
    try:
        user = User.query.get(session['user_id'])
        artist = user.artist_profile
        session_obj = CompetitionSession.query.get_or_404(session_id)
        
        # Verification : soit termine, soit publie
        is_published = (session_obj.status == 'COMPLETED') or session_obj.results_published
        
        if not is_published:
            flash("Les résultats de cette soirée ne sont pas encore publiés.", "warning")
            return redirect(url_for('artist.dashboard'))
        
        scores = Score.query.filter_by(artist_id=artist.id, session_id=session_id).join(Criterion).order_by(Criterion.id).all()
        total = sum(s.score for s in scores) if scores else 0
        comments = Comment.query.filter_by(artist_id=artist.id, session_id=session_id).all()
        
        allowed_visibilities = ScoreVisibility.query.filter_by(
            viewer_artist_id=artist.id, session_id=session_id
        ).all()
        allowed_artists = [v.target for v in allowed_visibilities]
        
        return render_template('artist/scores_detail.html', artist=artist, session=session_obj, scores=scores, total=round(total, 1), max_score=100, complete=len(scores) == 10, comments=comments, allowed_artists=allowed_artists)
                             
    except Exception as e:
        current_app.logger.error(f"Erreur detail notes: {e}")
        flash('Erreur lors du chargement des notes.', 'danger')
        return redirect(url_for('artist.dashboard'))


@artist_bp.route('/compare/<int:session_id>/<int:target_id>')
@artist_required
def compare_scores(session_id, target_id):
    user = User.query.get(session['user_id'])
    artist = user.artist_profile
    
    perm = ScoreVisibility.query.filter_by(
        viewer_artist_id=artist.id, target_artist_id=target_id, session_id=session_id
    ).first()
    
    if not perm:
        flash("Vous n'avez pas l'autorisation nécessaire pour voir les notes de cet artiste.", "danger")
        return redirect(url_for('artist.scores_detail', session_id=session_id))
        
    target_artist = Artist.query.get_or_404(target_id)
    session_obj = CompetitionSession.query.get_or_404(session_id)
    
    scores = Score.query.filter_by(artist_id=target_id, session_id=session_id).join(Criterion).order_by(Criterion.id).all()
    total = sum(s.score for s in scores) if scores else 0
    
    return render_template('artist/compare.html', target_artist=target_artist, session=session_obj, scores=scores, total=round(total, 1))


@artist_bp.route('/analytics')
@artist_required
def analytics():
    user = User.query.get(session['user_id'])
    artist = user.artist_profile
    
    criteria = Criterion.query.all()
    labels = [c.name for c in criteria]
    scores = []
    
    for c in criteria:
        avg = db.session.query(func.avg(Score.score)).filter_by(artist_id=artist.id, criterion_id=c.id).scalar()
        scores.append(round(float(avg), 1) if avg else 0)
        
    bad_comments = db.session.query(Comment, Score).join(Score, db.and_(
        Score.artist_id == Comment.artist_id, 
        Score.session_id == Comment.session_id
    )).filter(Comment.artist_id == artist.id, Score.score < 8).all()
    
    return render_template('artist/analytics.html', artist=artist, labels=labels, scores=scores, bad_comments=bad_comments)


@artist_bp.route('/ranking')
@artist_required
def ranking():
    try:
        user = User.query.get(session['user_id'])
        artist = user.artist_profile
        session_id = request.args.get('session_id', type=int)
        
        sessions = CompetitionSession.query.order_by(CompetitionSession.number).all()
        
        # Filtrer les sessions terminees ou publiees
        published_sessions = [s for s in sessions if s.status == 'COMPLETED' or s.results_published]
        
        sessions_to_calc = [s for s in published_sessions if s.id == session_id] if session_id else published_sessions
        
        ranking = []
        all_artists = Artist.query.filter_by(competition_status='ACTIVE').all()
        
        for other_artist in all_artists:
            total_points = 0
            for session_obj in sessions_to_calc:
                scores = Score.query.filter_by(artist_id=other_artist.id, session_id=session_obj.id).all()
                if scores and len(scores) == 10:
                    total_points += sum(s.score for s in scores)
            if total_points > 0:
                ranking.append({'artist': other_artist, 'total': round(total_points, 1)})
        
        ranking.sort(key=lambda x: x['total'], reverse=True)
        for i, item in enumerate(ranking):
            item['rank'] = i + 1
        
        return render_template('artist/ranking.html', artist=artist, ranking=ranking, sessions=published_sessions, current_session_id=session_id)
                             
    except Exception as e:
        current_app.logger.error(f"Erreur classement artiste: {e}")
        flash('Erreur lors du chargement du classement.', 'danger')
        return redirect(url_for('artist.dashboard'))