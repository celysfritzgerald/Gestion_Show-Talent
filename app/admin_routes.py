from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, current_app, session, jsonify
import os
from datetime import datetime
import math
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import func
from app import db
from app.models import (
    Poll, User, Artist, CompetitionSession, Criterion, Assignment, Score,
    Comment, Sponsor, Moment, ContactMessage, Lyric, FinanceCategory,
    FinanceTransaction, PollOption, PollVote, VoteConfig, VoteSession, PublicVote,  ScoreVisibility,
)
from app.permissions import admin_required, rate_limit
from app.utils import save_uploaded_file, delete_uploaded_file, validate_http_url
from app.services_ranking import (
    compute_ranking,
    get_sessions_for_ranking,
    get_matrix_for_session,
    invalidate_ranking_cache,
)

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


# ============================================================
# DASHBOARD
# ============================================================

@admin_bp.route('/')
@admin_required
def dashboard():
    """Dashboard administrateur"""
    try:
        total_artists = Artist.query.count()
        active_artists = Artist.query.filter_by(competition_status='ACTIVE').count()
        total_juries = User.query.filter_by(role='jury', account_status='ACTIVE').count()
        total_sessions = CompetitionSession.query.count()
        completed_sessions = CompetitionSession.query.filter_by(status='COMPLETED').count()
        total_criteria = Criterion.query.count()
        total_scores = Score.query.count()
        total_messages = ContactMessage.query.count()
        new_messages = ContactMessage.query.filter_by(status='NEW').count()
        total_sponsors = Sponsor.query.count()
        total_lyrics = Lyric.query.count()
        published_lyrics = Lyric.query.filter_by(is_published=True).count()

        now = datetime.now()

        return render_template('admin/dashboard.html',
                             total_artists=total_artists,
                             active_artists=active_artists,
                             total_juries=total_juries,
                             total_sessions=total_sessions,
                             completed_sessions=completed_sessions,
                             total_criteria=total_criteria,
                             total_scores=total_scores,
                             total_messages=total_messages,
                             new_messages=new_messages,
                             total_sponsors=total_sponsors,
                             total_lyrics=total_lyrics,
                             published_lyrics=published_lyrics,
                             now=now)
    except Exception as e:
        current_app.logger.error(f"Erreur dashboard admin: {str(e)}")
        flash('Erreur lors du chargement du dashboard.', 'danger')
        return render_template('admin/dashboard.html')


# ============================================================
# GESTION DES ARTISTES
# ============================================================

@admin_bp.route('/artists')
@admin_required
def artists():
    try:
        artists = Artist.query.join(User).order_by(User.last_name).all()
        return render_template('admin/artists.html', artists=artists)
    except Exception as e:
        current_app.logger.error(f"Erreur liste artistes: {str(e)}")
        flash('Erreur lors du chargement des artistes.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/artists/create', methods=['GET', 'POST'])
@admin_required
def create_artist():
    if request.method == 'POST':
        try:
            first_name = request.form.get('first_name', '').strip()
            last_name = request.form.get('last_name', '').strip()
            email = request.form.get('email', '').strip()
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()
            code = request.form.get('code', '').strip().upper()
            address = request.form.get('address', '').strip()
            biography = request.form.get('biography', '').strip()

            if not all([first_name, last_name, email, username, password, code]):
                flash('Tous les champs marqués * sont requis.', 'danger')
                return render_template('admin/artist_form.html')
            if any(len(value) > limit for value, limit in [(first_name, 100), (last_name, 100), (email, 255), (username, 100), (code, 20), (address, 500), (biography, 5000)]):
                flash('Un ou plusieurs champs sont trop longs.', 'danger')
                return render_template('admin/artist_form.html')
            try:
                email = validate_email(email, check_deliverability=False).normalized
            except EmailNotValidError:
                flash('Email invalide.', 'danger')
                return render_template('admin/artist_form.html')

            if User.query.filter_by(email=email).first():
                flash('Cet email est déjà utilisé.', 'danger')
                return render_template('admin/artist_form.html')

            if User.query.filter_by(username=username).first():
                flash('Ce nom d\'utilisateur est déjà utilisé.', 'danger')
                return render_template('admin/artist_form.html')

            if Artist.query.filter_by(code=code).first():
                flash('Ce code artiste est déjà utilisé.', 'danger')
                return render_template('admin/artist_form.html')

            user = User(
                first_name=first_name,
                last_name=last_name,
                email=email,
                username=username,
                role='artist',
                account_status='ACTIVE'
            )
            user.set_password(password)
            db.session.add(user)
            db.session.flush()

            artist = Artist(
                user_id=user.id,
                code=code,
                address=address,
                biography=biography,
                competition_status='ACTIVE'
            )

            if 'photo' in request.files and request.files['photo'].filename:
                try:
                    photo_filename = save_uploaded_file(request.files['photo'], 'artists')
                    if photo_filename:
                        artist.photo = photo_filename
                except ValueError as e:
                    flash(f'Erreur photo: {str(e)}', 'danger')
                    db.session.rollback()
                    return render_template('admin/artist_form.html')

            db.session.add(artist)
            db.session.commit()
            invalidate_ranking_cache()

            flash(f'Artiste {user.full_name()} créé avec succès!', 'success')
            return redirect(url_for('admin.artists'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erreur création artiste: {str(e)}")
            flash('Une erreur interne est survenue.', 'danger')
            return render_template('admin/artist_form.html')

    return render_template('admin/artist_form.html')


@admin_bp.route('/artists/<int:artist_id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_artist(artist_id):
    artist = Artist.query.get_or_404(artist_id)

    if request.method == 'POST':
        try:
            first_name = request.form.get('first_name', '').strip()
            last_name = request.form.get('last_name', '').strip()
            email = request.form.get('email', '').strip()
            username = request.form.get('username', '').strip()
            code = request.form.get('code', '').strip().upper()
            address = request.form.get('address', '').strip()
            biography = request.form.get('biography', '').strip()
            if not all([first_name, last_name, email, username, code]):
                flash('Les champs obligatoires sont requis.', 'danger')
                return render_template('admin/artist_form.html', artist=artist)
            try:
                email = validate_email(email, check_deliverability=False).normalized
            except EmailNotValidError:
                flash('Email invalide.', 'danger')
                return render_template('admin/artist_form.html', artist=artist)
            if User.query.filter(User.email == email, User.id != artist.user_id).first() or User.query.filter(User.username == username, User.id != artist.user_id).first():
                flash("Email ou nom d'utilisateur déjà utilisé.", "danger")
                return render_template('admin/artist_form.html', artist=artist)
            if Artist.query.filter(Artist.code == code, Artist.id != artist.id).first():
                flash('Ce code artiste est déjà utilisé.', 'danger')
                return render_template('admin/artist_form.html', artist=artist)
            if any(len(value) > limit for value, limit in [(first_name, 100), (last_name, 100), (email, 255), (username, 100), (code, 20), (address, 500), (biography, 5000)]):
                flash('Un ou plusieurs champs sont trop longs.', 'danger')
                return render_template('admin/artist_form.html', artist=artist)
            artist.user.first_name = first_name
            artist.user.last_name = last_name
            artist.user.email = email
            artist.user.username = username

            artist.code = code
            artist.address = address
            artist.biography = biography

            if request.form.get('password', '').strip():
                if len(request.form['password'].strip()) < 8:
                    flash('Le mot de passe doit contenir au moins 8 caractères.', 'danger')
                    return render_template('admin/artist_form.html', artist=artist)
                artist.user.set_password(request.form['password'])

            if 'photo' in request.files and request.files['photo'].filename:
                try:
                    if artist.photo:
                        delete_uploaded_file(artist.photo, 'artists')

                    photo_filename = save_uploaded_file(request.files['photo'], 'artists')
                    if photo_filename:
                        artist.photo = photo_filename
                except ValueError as e:
                    flash(f'Erreur photo: {str(e)}', 'danger')
                    return render_template('admin/artist_form.html', artist=artist)

            db.session.commit()
            invalidate_ranking_cache()
            flash('Artiste mis à jour avec succès!', 'success')
            return redirect(url_for('admin.artists'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erreur modification artiste: {str(e)}")
            flash('Une erreur interne est survenue.', 'danger')

    return render_template('admin/artist_form.html', artist=artist)


@admin_bp.route('/artists/<int:artist_id>/toggle-status', methods=['POST'])
@admin_required
def toggle_artist_account_status(artist_id):
    try:
        artist = Artist.query.get_or_404(artist_id)
        if artist.user.account_status == 'ACTIVE':
            artist.user.account_status = 'INACTIVE'
            flash(f'Compte de {artist.user.full_name()} désactivé.', 'info')
        else:
            artist.user.account_status = 'ACTIVE'
            flash(f'Compte de {artist.user.full_name()} activé.', 'success')
        db.session.commit()
        invalidate_ranking_cache()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur toggle status artiste: {str(e)}")
        flash('Erreur lors de la modification du statut.', 'danger')
    return redirect(url_for('admin.artists'))


@admin_bp.route('/artists/<int:artist_id>/toggle-competition', methods=['POST'])
@admin_required
def toggle_artist_competition_status(artist_id):
    try:
        artist = Artist.query.get_or_404(artist_id)
        if artist.competition_status == 'ACTIVE':
            artist.competition_status = 'ELIMINATED'
            flash(f'{artist.code} - {artist.user.full_name()} éliminé de la compétition.', 'warning')
        else:
            artist.competition_status = 'ACTIVE'
            flash(f'{artist.code} - {artist.user.full_name()} réintégré dans la compétition.', 'success')
        db.session.commit()
        invalidate_ranking_cache()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur toggle competition artiste: {str(e)}")
        flash('Erreur lors de la modification du statut.', 'danger')
    return redirect(url_for('admin.artists'))


# ============================================================
# GESTION DES JURYS
# ============================================================

@admin_bp.route('/juries')
@admin_required
def juries():
    try:
        juries = User.query.filter_by(role='jury').all()
        return render_template('admin/juries.html', juries=juries)
    except Exception as e:
        current_app.logger.error(f"Erreur liste jurys: {str(e)}")
        flash('Erreur lors du chargement des jurys.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/juries/create', methods=['GET', 'POST'])
@admin_required
def create_jury():
    if request.method == 'POST':
        try:
            first_name = request.form.get('first_name', '').strip()
            last_name = request.form.get('last_name', '').strip()
            email = request.form.get('email', '').strip()
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()

            if not all([first_name, last_name, email, username, password]):
                flash('Tous les champs sont requis.', 'danger')
                return render_template('admin/jury_form.html')
            try:
                email = validate_email(email, check_deliverability=False).normalized
            except EmailNotValidError:
                flash('Email invalide.', 'danger')
                return render_template('admin/jury_form.html')
            if any(len(value) > limit for value, limit in [(first_name, 100), (last_name, 100), (email, 255), (username, 100)]):
                flash('Un ou plusieurs champs sont trop longs.', 'danger')
                return render_template('admin/jury_form.html')

            if User.query.filter_by(email=email).first():
                flash('Cet email est déjà utilisé.', 'danger')
                return render_template('admin/jury_form.html')

            if User.query.filter_by(username=username).first():
                flash('Ce nom d\'utilisateur est déjà utilisé.', 'danger')
                return render_template('admin/jury_form.html')

            user = User(
                first_name=first_name,
                last_name=last_name,
                email=email,
                username=username,
                role='jury',
                account_status='ACTIVE'
            )
            user.set_password(password)
            db.session.add(user)
            db.session.commit()

            flash(f'Jury {user.full_name()} créé avec succès!', 'success')
            return redirect(url_for('admin.juries'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erreur création jury: {str(e)}")
            flash('Une erreur interne est survenue.', 'danger')

    return render_template('admin/jury_form.html')


@admin_bp.route('/juries/<int:user_id>/toggle-status', methods=['POST'])
@admin_required
def toggle_jury_status(user_id):
    try:
        user = User.query.get_or_404(user_id)
        if user.role != 'jury':
            abort(400)
        if user.account_status == 'ACTIVE':
            user.account_status = 'INACTIVE'
            flash(f'{user.full_name()} désactivé.', 'info')
        else:
            user.account_status = 'ACTIVE'
            flash(f'{user.full_name()} activé.', 'success')
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur toggle status jury: {str(e)}")
        flash('Erreur lors de la modification du statut.', 'danger')
    return redirect(url_for('admin.juries'))


# ============================================================
# GESTION DES CRITÈRES
# ============================================================

@admin_bp.route('/criteria')
@admin_required
def criteria():
    try:
        criteria = Criterion.query.all()
        return render_template('admin/criteria.html', criteria=criteria)
    except Exception as e:
        current_app.logger.error(f"Erreur liste critères: {str(e)}")
        flash('Erreur lors du chargement des critères.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/criteria/create', methods=['POST'])
@admin_required
def create_criterion():
    try:
        name = request.form.get('name', '').strip()
        if not name:
            flash('Le nom du critère est requis.', 'danger')
            return redirect(url_for('admin.criteria'))
        if len(name) > 100 or len(request.form.get('description', '').strip()) > 5000:
            flash('Le nom ou la description est trop long.', 'danger')
            return redirect(url_for('admin.criteria'))
        if Criterion.query.count() >= 10:
            flash('La compétition doit conserver exactement 10 critères.', 'danger')
            return redirect(url_for('admin.criteria'))
        if Criterion.query.filter(func.lower(Criterion.name) == name.lower()).first():
            flash('Ce critère existe déjà.', 'danger')
            return redirect(url_for('admin.criteria'))

        criterion = Criterion(
            name=name,
            description=request.form.get('description', '').strip(),
            max_score=10
        )
        db.session.add(criterion)
        db.session.commit()
        flash('Critère créé avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur création critère: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.criteria'))


@admin_bp.route('/criteria/<int:criterion_id>/edit', methods=['POST'])
@admin_required
def edit_criterion(criterion_id):
    criterion = Criterion.query.get_or_404(criterion_id)
    try:
        name = request.form.get('name', '').strip()
        if not name:
            flash('Le nom du critère est requis.', 'danger')
            return redirect(url_for('admin.criteria'))
        criterion.name = name
        criterion.description = request.form.get('description', '').strip()
        db.session.commit()
        flash('Critère mis à jour avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur modification critère: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.criteria'))


@admin_bp.route('/criteria/<int:criterion_id>/delete', methods=['POST'])
@admin_required
def delete_criterion(criterion_id):
    criterion = Criterion.query.get_or_404(criterion_id)
    try:
        if Criterion.query.count() <= 10:
            flash('La compétition doit conserver exactement 10 critères.', 'danger')
            return redirect(url_for('admin.criteria'))
        if Assignment.query.filter_by(criterion_id=criterion_id).first():
            flash('Ce critère est utilisé dans des affectations et ne peut pas être supprimé.', 'danger')
            return redirect(url_for('admin.criteria'))

        if Score.query.filter_by(criterion_id=criterion_id).first():
            flash('Ce critère a déjà des notes et ne peut pas être supprimé.', 'danger')
            return redirect(url_for('admin.criteria'))

        db.session.delete(criterion)
        db.session.commit()
        flash('Critère supprimé avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression critère: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.criteria'))


@admin_bp.route('/criteria/<int:criterion_id>/force-delete', methods=['POST'])
@admin_required
def force_delete_criterion(criterion_id):
    criterion = Criterion.query.get_or_404(criterion_id)
    try:
        if Criterion.query.count() <= 10:
            flash('La compétition doit conserver exactement 10 critères.', 'danger')
            return redirect(url_for('admin.criteria'))
        assignments_count = Assignment.query.filter_by(criterion_id=criterion_id).count()
        scores_count = Score.query.filter_by(criterion_id=criterion_id).count()

        Assignment.query.filter_by(criterion_id=criterion_id).delete()
        Score.query.filter_by(criterion_id=criterion_id).delete()

        db.session.delete(criterion)
        db.session.commit()
        invalidate_ranking_cache()

        flash(f'Critère supprimé avec succès! ({assignments_count} affectations et {scores_count} notes supprimées)', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur force delete critère: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.criteria'))


# ============================================================
# GESTION DES DIMANCHES
# ============================================================

@admin_bp.route('/sundays')
@admin_required
def sundays():
    try:
        sessions = CompetitionSession.query.order_by(CompetitionSession.number).all()
        juries = User.query.filter_by(role='jury', account_status='ACTIVE').all()
        criteria = Criterion.query.all()
        artists = Artist.query.filter_by(competition_status='ACTIVE').all()

        admin_user = User.query.filter_by(role='admin').first()

        session_assignments = {}
        jury_assignments = {}
        jury_criteria_count = {}

        for session in sessions:
            assignments = Assignment.query.filter_by(session_id=session.id).all()
            session_assignments[session.id] = assignments

            for assignment in assignments:
                jury_id = assignment.evaluator_user_id
                if session.id not in jury_assignments:
                    jury_assignments[session.id] = {}
                if jury_id not in jury_assignments[session.id]:
                    jury_assignments[session.id][jury_id] = []
                jury_assignments[session.id][jury_id].append(assignment)

            jury_criteria_count[session.id] = {}
            for jury in juries:
                count = Assignment.query.filter_by(
                    session_id=session.id,
                    evaluator_user_id=jury.id
                ).count()
                jury_criteria_count[session.id][jury.id] = count

        return render_template('admin/sundays.html',
                             sessions=sessions,
                             juries=juries,
                             criteria=criteria,
                             artists=artists,
                             admin_user=admin_user,
                             session_assignments=session_assignments,
                             jury_assignments=jury_assignments,
                             jury_criteria_count=jury_criteria_count)
    except Exception as e:
        current_app.logger.error(f"Erreur gestion dimanches: {str(e)}")
        flash('Erreur lors du chargement de la page.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/sundays/create', methods=['POST'])
@admin_required
def create_sunday():
    try:
        number = int(request.form.get('number', 0))
        date_str = request.form.get('date', '')

        if number < 1 or number > 6:
            flash('Le numéro de session doit être compris entre 1 et 6.', 'danger')
            return redirect(url_for('admin.sundays'))

        if not date_str:
            flash('La date est requise.', 'danger')
            return redirect(url_for('admin.sundays'))

        date = datetime.strptime(date_str, '%Y-%m-%d').date()

        if CompetitionSession.query.filter_by(number=number).first():
            flash(f'Le dimanche numéro {number} existe déjà.', 'danger')
            return redirect(url_for('admin.sundays'))

        session = CompetitionSession(
            number=number,
            date=date,
            status='PENDING'
        )
        db.session.add(session)
        db.session.commit()

        flash(f'Dimanche {number} créé avec succès!', 'success')
    except ValueError:
        flash('Format de date invalide.', 'danger')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur création dimanche: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.sundays'))


@admin_bp.route('/sundays/<int:session_id>/edit', methods=['POST'])
@admin_required
def edit_sunday(session_id):
    session_obj = CompetitionSession.query.get_or_404(session_id)
    try:
        number = request.form.get('number')
        date_str = request.form.get('date')

        if number:
            number = int(number)
            if number < 1 or number > 6:
                flash('Le numéro de session doit être compris entre 1 et 6.', 'danger')
                return redirect(url_for('admin.sundays'))
            existing = CompetitionSession.query.filter_by(number=number).first()
            if existing and existing.id != session_id:
                flash(f'Le dimanche numéro {number} existe déjà.', 'danger')
                return redirect(url_for('admin.sundays'))
            session_obj.number = number

        if date_str:
            session_obj.date = datetime.strptime(date_str, '%Y-%m-%d').date()

        db.session.commit()
        flash('Dimanche mis à jour avec succès!', 'success')
    except ValueError:
        flash('Format de données ou date invalide.', 'danger')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur modification dimanche: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.sundays'))


@admin_bp.route('/sundays/<int:session_id>/delete', methods=['POST'])
@admin_required
def delete_sunday(session_id):
    session_obj = CompetitionSession.query.get_or_404(session_id)
    try:
        Assignment.query.filter_by(session_id=session_id).delete()
        Score.query.filter_by(session_id=session_id).delete()
        Moment.query.filter_by(session_id=session_id).delete()

        db.session.delete(session_obj)
        db.session.commit()
        invalidate_ranking_cache()
        flash('Dimanche et ses données associées ont été supprimés avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression dimanche: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.sundays'))


@admin_bp.route('/sundays/<int:session_id>/assign', methods=['POST'])
@admin_required
def assign_criteria(session_id):
    try:
        jury_data = {}
        admin_criteria = []

        for key in request.form.keys():
            if key.startswith('jury_') and key.endswith('_criteria[]'):
                jury_id = key.replace('jury_', '').replace('_criteria[]', '')
                if jury_id.isdigit():
                    jury_id = int(jury_id)
                    values = request.form.getlist(key)
                    criteria_list = [int(v) for v in values if v and v.isdigit()]
                    if criteria_list:
                        jury_data[jury_id] = criteria_list

        admin_values = request.form.getlist('admin_criteria[]')
        admin_criteria = [int(v) for v in admin_values if v and v.isdigit()]

        admin_user_id = request.form.get('admin_user_id')
        if admin_user_id and admin_user_id.isdigit():
            admin_user_id = int(admin_user_id)
        session_obj = CompetitionSession.query.get_or_404(session_id)
        current_admin = db.session.get(User, session.get('user_id'))
        if not admin_user_id:
            admin_user_id = current_admin.id
        admin_user = User.query.filter_by(id=admin_user_id, role='admin', account_status='ACTIVE').first()
        if not admin_user:
            flash('Administrateur invalide.', 'danger')
            return redirect(url_for('admin.sundays'))

        all_criteria = []
        for jury_id, criteria_list in jury_data.items():
            all_criteria.extend(criteria_list)
        all_criteria.extend(admin_criteria)

        if len(all_criteria) != 10:
            flash('Une session doit avoir exactement 10 critères affectés.', 'danger')
            return redirect(url_for('admin.sundays'))

        if len(all_criteria) != len(set(all_criteria)):
            flash('Un même critère ne peut pas être attribué plusieurs fois.', 'danger')
            return redirect(url_for('admin.sundays'))

        for criterion_id in all_criteria:
            if not Criterion.query.get(criterion_id):
                flash(f'Critère ID {criterion_id} invalide.', 'danger')
                return redirect(url_for('admin.sundays'))

        for jury_id in jury_data.keys():
            if not User.query.filter_by(id=jury_id, role='jury', account_status='ACTIVE').first():
                flash(f'Jury ID {jury_id} invalide ou inactif.', 'danger')
                return redirect(url_for('admin.sundays'))

        Assignment.query.filter_by(session_id=session_id).delete()

        for jury_id, criteria_list in jury_data.items():
            for criterion_id in criteria_list:
                assignment = Assignment(
                    session_id=session_id,
                    criterion_id=criterion_id,
                    evaluator_user_id=jury_id
                )
                db.session.add(assignment)

        if admin_user_id:
            for criterion_id in admin_criteria:
                assignment = Assignment(
                    session_id=session_id,
                    criterion_id=criterion_id,
                    evaluator_user_id=admin_user_id
                )
                db.session.add(assignment)

        db.session.commit()
        flash('Affectations mises à jour avec succès!', 'success')

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur assignation critères: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')

    return redirect(url_for('admin.sundays'))


@admin_bp.route('/sundays/<int:session_id>/status', methods=['POST'])
@admin_required
def update_session_status(session_id):
    try:
        session_obj = CompetitionSession.query.get_or_404(session_id)
        new_status = request.form.get('status', '')

        if new_status not in ['PENDING', 'IN_PROGRESS', 'COMPLETED']:
            flash('Statut invalide.', 'danger')
            return redirect(url_for('admin.sundays'))

        session_obj.status = new_status
        db.session.commit()
        flash('Statut mis à jour avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur mise à jour statut: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.sundays'))


# ============================================================
# GESTION DES AFFECTATIONS
# ============================================================

@admin_bp.route('/assignments/<int:assignment_id>/delete', methods=['POST'])
@admin_required
def delete_assignment(assignment_id):
    try:
        assignment = Assignment.query.get_or_404(assignment_id)
        db.session.delete(assignment)
        db.session.commit()
        flash('Affectation supprimée avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression affectation: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')

    return redirect(url_for('admin.sundays'))


@admin_bp.route('/assignments/<int:assignment_id>/edit', methods=['POST'])
@admin_required
def edit_assignment(assignment_id):
    try:
        assignment = Assignment.query.get_or_404(assignment_id)

        new_jury_id = request.form.get('jury_id')
        new_criterion_id = request.form.get('criterion_id')

        if new_criterion_id:
            existing = Assignment.query.filter_by(
                session_id=assignment.session_id,
                criterion_id=new_criterion_id
            ).first()
            if existing and existing.id != assignment_id:
                flash('Ce critère est déjà attribué à un autre évaluateur pour cette session.', 'danger')
                return redirect(url_for('admin.sundays'))

        if new_jury_id:
            jury = User.query.filter_by(id=new_jury_id, role='jury', account_status='ACTIVE').first()
            if not jury:
                flash('Jury invalide.', 'danger')
                return redirect(url_for('admin.sundays'))
            assignment.evaluator_user_id = new_jury_id

        if new_criterion_id:
            criterion = Criterion.query.get(new_criterion_id)
            if not criterion:
                flash('Critère invalide.', 'danger')
                return redirect(url_for('admin.sundays'))
            assignment.criterion_id = new_criterion_id

        db.session.commit()
        flash('Affectation modifiée avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur modification affectation: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')

    return redirect(url_for('admin.sundays'))


# ============================================================
# GESTION DES SPONSORS
# ============================================================

@admin_bp.route('/sponsors')
@admin_required
def sponsors():
    try:
        sponsors = Sponsor.query.all()
        return render_template('admin/sponsors.html', sponsors=sponsors)
    except Exception as e:
        current_app.logger.error(f"Erreur liste sponsors: {str(e)}")
        flash('Erreur lors du chargement des sponsors.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/sponsors/create', methods=['POST'])
@admin_required
def create_sponsor():
    try:
        name = request.form.get('name', '').strip()
        website = request.form.get('website', '').strip()

        if not name:
            flash('Le nom du sponsor est requis.', 'danger')
            return redirect(url_for('admin.sponsors'))

        if len(name) > 200:
            flash('Nom du sponsor trop long.', 'danger')
            return redirect(url_for('admin.sponsors'))
        try:
            website = validate_http_url(website) if website else None
        except ValueError as exc:
            flash(str(exc), 'danger')
            return redirect(url_for('admin.sponsors'))

        if 'logo' not in request.files or not request.files['logo'].filename:
            flash('Un logo est requis.', 'danger')
            return redirect(url_for('admin.sponsors'))

        logo_filename = save_uploaded_file(request.files['logo'], 'sponsors')

        sponsor = Sponsor(
            name=name,
            logo=logo_filename,
            website=website if website else None
        )
        db.session.add(sponsor)
        db.session.commit()

        flash('Sponsor ajouté avec succès!', 'success')
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur création sponsor: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.sponsors'))


@admin_bp.route('/sponsors/<int:sponsor_id>/delete', methods=['POST'])
@admin_required
def delete_sponsor(sponsor_id):
    sponsor = Sponsor.query.get_or_404(sponsor_id)
    try:
        if sponsor.logo:
            delete_uploaded_file(sponsor.logo, 'sponsors')
        db.session.delete(sponsor)
        db.session.commit()
        flash('Sponsor supprimé avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression sponsor: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.sponsors'))


# ============================================================
# GESTION DES MOMENTS FORTS
# ============================================================

@admin_bp.route('/moments')
@admin_required
def moments():
    try:
        moments = Moment.query.order_by(Moment.created_at.desc()).all()
        sessions = CompetitionSession.query.all()
        return render_template('admin/moments.html', moments=moments, sessions=sessions)
    except Exception as e:
        current_app.logger.error(f"Erreur liste moments: {str(e)}")
        flash('Erreur lors du chargement des moments.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/moments/create', methods=['POST'])
@admin_required
def create_moment():
    try:
        caption = request.form.get('caption', '').strip()
        session_id = request.form.get('session_id')

        if 'image' not in request.files or not request.files['image'].filename:
            flash('Une image est requise.', 'danger')
            return redirect(url_for('admin.moments'))

        image_filename = save_uploaded_file(request.files['image'], 'moments')

        if len(caption) > 500:
            flash('La légende est trop longue.', 'danger')
            delete_uploaded_file(image_filename, 'moments')
            return redirect(url_for('admin.moments'))
        if session_id:
            try:
                session_id = int(session_id)
            except (TypeError, ValueError):
                delete_uploaded_file(image_filename, 'moments')
                flash('Dimanche invalide.', 'danger')
                return redirect(url_for('admin.moments'))
            if not CompetitionSession.query.get(session_id):
                delete_uploaded_file(image_filename, 'moments')
                flash('Dimanche invalide.', 'danger')
                return redirect(url_for('admin.moments'))
        moment = Moment(
            image=image_filename,
            caption=caption if caption else None,
            session_id=session_id if session_id else None
        )
        db.session.add(moment)
        db.session.commit()

        flash('Moment ajouté avec succès!', 'success')
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur création moment: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.moments'))


@admin_bp.route('/moments/<int:moment_id>/delete', methods=['POST'])
@admin_required
def delete_moment(moment_id):
    moment = Moment.query.get_or_404(moment_id)
    try:
        if moment.image:
            delete_uploaded_file(moment.image, 'moments')
        db.session.delete(moment)
        db.session.commit()
        flash('Moment supprimé avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression moment: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.moments'))


# ============================================================
# CRUD ADMIN POUR SES CRITÈRES
# ============================================================

@admin_bp.route('/admin-evaluate/<int:session_id>')
@admin_required
def admin_evaluate(session_id):
    user_id = session['user_id']

    try:
        session_obj = CompetitionSession.query.get_or_404(session_id)
        if session_obj.status == 'COMPLETED':
            flash('Cette session est déjà terminée.', 'warning')
            return redirect(url_for('admin.dashboard'))

        admin_criteria = Criterion.query.join(
            Assignment, Criterion.id == Assignment.criterion_id
        ).filter(
            Assignment.session_id == session_id,
            Assignment.evaluator_user_id == user_id
        ).all()

        if not admin_criteria:
            flash('Vous n\'avez pas de critères assignés pour ce dimanche.', 'warning')
            return redirect(url_for('admin.sundays'))

        artists = Artist.query.filter_by(competition_status='ACTIVE').all()

        scores = {}
        for artist in artists:
            for criterion in admin_criteria:
                score = Score.query.filter_by(
                    artist_id=artist.id,
                    session_id=session_id,
                    criterion_id=criterion.id,
                    evaluator_id=user_id
                ).first()
                if score:
                    scores[f"{artist.id}_{criterion.id}"] = round(score.score, 1)

        return render_template('admin/admin_evaluate.html',
                             session=session_obj,
                             criteria=admin_criteria,
                             artists=artists,
                             scores=scores)

    except Exception as e:
        current_app.logger.error(f"Erreur évaluation admin: {str(e)}")
        flash('Erreur lors du chargement de la page d\'évaluation.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/api/admin-save-score', methods=['POST'])
@admin_required
def admin_save_score():
    """API pour sauvegarder une note de l'administrateur"""
    user_id = session['user_id']

    try:
        data = request.get_json(silent=True) or {}
        if not data:
            return jsonify({'error': 'Données JSON invalides'}), 400

        artist_id = data.get('artist_id')
        session_id = data.get('session_id')
        criterion_id = data.get('criterion_id')
        score_value = data.get('score')

        if not all([artist_id, session_id, criterion_id, score_value is not None]):
            return jsonify({'error': 'Tous les champs sont requis'}), 400

        try:
            score_value = float(score_value)
            if not math.isfinite(score_value):
                raise ValueError
            score_value = round(score_value, 1)
            if score_value < 0 or score_value > 10:
                return jsonify({'error': 'La note doit être entre 0 et 10'}), 400
        except (ValueError, TypeError):
            return jsonify({'error': 'Note invalide'}), 400

        assignment = Assignment.query.filter_by(
            session_id=session_id,
            criterion_id=criterion_id,
            evaluator_user_id=user_id
        ).first()

        if not assignment:
            return jsonify({'error': 'Vous n\'êtes pas autorisé à noter ce critère'}), 403

        artist = Artist.query.get(artist_id)
        if not artist:
            return jsonify({'error': 'Artiste invalide'}), 404

        if artist.is_eliminated():
            return jsonify({'error': 'Artiste éliminé'}), 403

        session_obj = CompetitionSession.query.get(session_id)
        if not session_obj:
            return jsonify({'error': 'Session invalide'}), 404

        if session_obj.status != 'IN_PROGRESS':
            return jsonify({"error": "Cette session n'est pas ouverte à l'évaluation"}), 403

        existing_score = Score.query.filter_by(
            artist_id=artist_id,
            session_id=session_id,
            criterion_id=criterion_id,
            evaluator_id=user_id
        ).first()

        if existing_score:
            existing_score.score = score_value
            existing_score.updated_at = datetime.utcnow()
            db.session.commit()
            invalidate_ranking_cache()   # ✅ AJOUT
            return jsonify({
                'success': True,
                'score': score_value,
                'message': 'Note mise à jour avec succès'
            })
        else:
            new_score = Score(
                artist_id=artist_id,
                session_id=session_id,
                criterion_id=criterion_id,
                evaluator_id=user_id,
                score=score_value,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(new_score)
            db.session.commit()
            invalidate_ranking_cache()   # ✅ AJOUT
            return jsonify({
                'success': True,
                'score': score_value,
                'message': 'Note ajoutée avec succès'
            })

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur sauvegarde note admin: {str(e)}")
        current_app.logger.exception('Erreur API admin')
        return jsonify({'error': 'Erreur serveur', 'success': False}), 500


@admin_bp.route('/api/admin-delete-score', methods=['POST'])
@admin_required
def admin_delete_score():
    """API pour supprimer une note de l'administrateur"""
    user_id = session['user_id']

    try:
        data = request.get_json(silent=True) or {}
        if not data:
            return jsonify({'error': 'Données JSON invalides'}), 400

        artist_id = data.get('artist_id')
        session_id = data.get('session_id')
        criterion_id = data.get('criterion_id')

        if not all([artist_id, session_id, criterion_id]):
            return jsonify({'error': 'Tous les champs sont requis'}), 400

        assignment = Assignment.query.filter_by(
            session_id=session_id,
            criterion_id=criterion_id,
            evaluator_user_id=user_id
        ).first()

        if not assignment:
            return jsonify({'error': 'Vous n\'êtes pas autorisé'}), 403

        score = Score.query.filter_by(
            artist_id=artist_id,
            session_id=session_id,
            criterion_id=criterion_id,
            evaluator_id=user_id
        ).first()

        if not score:
            return jsonify({'error': 'Note non trouvée'}), 404

        db.session.delete(score)
        db.session.commit()
        invalidate_ranking_cache()   # ✅ AJOUT

        return jsonify({
            'success': True,
            'message': 'Note supprimée avec succès'
        })

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression note admin: {str(e)}")
        current_app.logger.exception('Erreur API admin')
        return jsonify({'error': 'Erreur serveur', 'success': False}), 500


# ============================================================
# GESTION DES MESSAGES
# ============================================================

@admin_bp.route('/messages')
@admin_required
def messages():
    try:
        messages = ContactMessage.query.order_by(ContactMessage.created_at.desc()).all()
        return render_template('admin/messages.html', messages=messages)
    except Exception as e:
        current_app.logger.error(f"Erreur liste messages: {str(e)}")
        flash('Erreur lors du chargement des messages.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/messages/<int:message_id>/mark-read', methods=['POST'])
@admin_required
def mark_message_read(message_id):
    try:
        message = ContactMessage.query.get_or_404(message_id)
        message.status = 'READ'
        db.session.commit()
        flash('Message marqué comme lu.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur lors du marquage du message.', 'danger')
    return redirect(url_for('admin.messages'))


@admin_bp.route('/messages/<int:message_id>/delete', methods=['POST'])
@admin_required
def delete_message(message_id):
    try:
        message = ContactMessage.query.get_or_404(message_id)
        db.session.delete(message)
        db.session.commit()
        flash('Message supprimé avec succès.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur lors de la suppression du message.', 'danger')
    return redirect(url_for('admin.messages'))


# ============================================================
# GESTION DES PAROLES (LYRICS)
# ============================================================

@admin_bp.route('/lyrics')
@admin_required
def lyrics():
    try:
        lyrics_list = Lyric.query.order_by(Lyric.created_at.desc()).all()
        return render_template('admin/lyrics.html', lyrics=lyrics_list)
    except Exception as e:
        current_app.logger.error(f"Erreur liste lyrics: {str(e)}")
        flash('Erreur lors du chargement des paroles.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/lyrics/create', methods=['POST'])
@admin_required
def create_lyric():
    try:
        artist_name = request.form.get('artist_name', '').strip()
        artist_code = request.form.get('artist_code', '').strip().upper()
        song_title = request.form.get('song_title', '').strip()
        content = request.form.get('content', '').strip()
        is_published = request.form.get('is_published') == 'on'

        if not all([artist_name, artist_code, song_title, content]):
            flash('Le nom, le code, le titre et les paroles sont requis.', 'danger')
            return redirect(url_for('admin.lyrics'))

        if len(artist_name) > 150 or len(artist_code) > 20 or len(song_title) > 200 or len(content) > 5000:
            flash('Un ou plusieurs champs sont trop longs.', 'danger')
            return redirect(url_for('admin.lyrics'))

        artist_photo = None
        if 'artist_photo' in request.files and request.files['artist_photo'].filename:
            try:
                artist_photo = save_uploaded_file(request.files['artist_photo'], 'lyrics')
            except ValueError as e:
                flash(f'Erreur photo: {str(e)}', 'danger')
                return redirect(url_for('admin.lyrics'))

        lyric = Lyric(
            artist_name=artist_name,
            artist_code=artist_code,
            artist_photo=artist_photo,
            song_title=song_title,
            content=content,
            is_published=is_published
        )
        db.session.add(lyric)
        db.session.commit()

        flash(f'Paroles "{song_title}" ajoutées avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur création lyric: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.lyrics'))


@admin_bp.route('/lyrics/<int:lyric_id>/edit', methods=['POST'])
@admin_required
def edit_lyric(lyric_id):
    lyric = Lyric.query.get_or_404(lyric_id)
    try:
        artist_name = request.form.get('artist_name', '').strip()
        artist_code = request.form.get('artist_code', '').strip().upper()
        song_title = request.form.get('song_title', '').strip()
        content = request.form.get('content', '').strip()
        is_published = request.form.get('is_published') == 'on'

        if not all([artist_name, artist_code, song_title, content]):
            flash('Tous les champs obligatoires sont requis.', 'danger')
            return redirect(url_for('admin.lyrics'))

        if len(artist_name) > 150 or len(artist_code) > 20 or len(song_title) > 200 or len(content) > 5000:
            flash('Un ou plusieurs champs sont trop longs.', 'danger')
            return redirect(url_for('admin.lyrics'))

        lyric.artist_name = artist_name
        lyric.artist_code = artist_code
        lyric.song_title = song_title
        lyric.content = content
        lyric.is_published = is_published

        if 'artist_photo' in request.files and request.files['artist_photo'].filename:
            try:
                if lyric.artist_photo:
                    delete_uploaded_file(lyric.artist_photo, 'lyrics')
                new_photo = save_uploaded_file(request.files['artist_photo'], 'lyrics')
                if new_photo:
                    lyric.artist_photo = new_photo
            except ValueError as e:
                flash(f'Erreur photo: {str(e)}', 'danger')
                return redirect(url_for('admin.lyrics'))

        db.session.commit()
        flash('Paroles mises à jour avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur modification lyric: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.lyrics'))


@admin_bp.route('/lyrics/<int:lyric_id>/delete', methods=['POST'])
@admin_required
def delete_lyric(lyric_id):
    lyric = Lyric.query.get_or_404(lyric_id)
    try:
        if lyric.artist_photo:
            delete_uploaded_file(lyric.artist_photo, 'lyrics')
        db.session.delete(lyric)
        db.session.commit()
        flash('Paroles supprimées avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression lyric: {str(e)}")
        flash('Une erreur interne est survenue.', 'danger')
    return redirect(url_for('admin.lyrics'))


@admin_bp.route('/lyrics/<int:lyric_id>/toggle-publish', methods=['POST'])
@admin_required
def toggle_lyric_publish(lyric_id):
    lyric = Lyric.query.get_or_404(lyric_id)
    try:
        lyric.is_published = not lyric.is_published
        db.session.commit()
        status = "publiée" if lyric.is_published else "dépubliée"
        flash(f'Parole {status} avec succès!', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur lors du changement de statut.', 'danger')
    return redirect(url_for('admin.lyrics'))


# ============================================================
# GESTION FINANCIÈRE
# ============================================================

@admin_bp.route('/finance')
@admin_required
def finance():
    try:
        total_income = db.session.query(func.coalesce(func.sum(FinanceTransaction.amount), 0)).filter(
            FinanceTransaction.type == 'income'
        ).scalar() or 0

        total_expense = db.session.query(func.coalesce(func.sum(FinanceTransaction.amount), 0)).filter(
            FinanceTransaction.type == 'expense'
        ).scalar() or 0

        balance = float(total_income) - float(total_expense)

        categories = FinanceCategory.query.order_by(FinanceCategory.type, FinanceCategory.name).all()

        transactions = FinanceTransaction.query.order_by(
            FinanceTransaction.transaction_date.desc(),
            FinanceTransaction.created_at.desc()
        ).limit(50).all()

        category_totals = {}
        for cat in categories:
            cat_total = db.session.query(func.coalesce(func.sum(FinanceTransaction.amount), 0)).filter(
                FinanceTransaction.category_id == cat.id
            ).scalar() or 0
            category_totals[cat.id] = float(cat_total)

        return render_template('admin/finance.html',
                             total_income=float(total_income),
                             total_expense=float(total_expense),
                             balance=balance,
                             categories=categories,
                             transactions=transactions,
                             category_totals=category_totals)
    except Exception as e:
        current_app.logger.error(f"Erreur finance: {str(e)}")
        flash('Erreur lors du chargement de la page finance.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/finance/transaction/create', methods=['POST'])
@admin_required
def create_transaction():
    try:
        t_type = request.form.get('type', '').strip()
        category_id = request.form.get('category_id')
        amount_str = request.form.get('amount', '').strip()
        description = request.form.get('description', '').strip()
        source = request.form.get('source', '').strip()
        reference = request.form.get('reference', '').strip()
        transaction_date_str = request.form.get('transaction_date', '').strip()
        currency = request.form.get('currency', 'HTG').strip()

        if t_type not in ('income', 'expense'):
            flash('Type invalide.', 'danger')
            return redirect(url_for('admin.finance'))

        if not description:
            flash('La description est requise.', 'danger')
            return redirect(url_for('admin.finance'))

        if len(description) > 500 or len(source) > 200 or len(reference) > 100:
            flash('Un ou plusieurs champs sont trop longs.', 'danger')
            return redirect(url_for('admin.finance'))

        try:
            amount = float(amount_str)
            if amount <= 0 or amount > 999999999.99:
                raise ValueError
            amount = round(amount, 2)
        except (ValueError, TypeError):
            flash('Montant invalide.', 'danger')
            return redirect(url_for('admin.finance'))

        if transaction_date_str:
            try:
                transaction_date = datetime.strptime(transaction_date_str, '%Y-%m-%d').date()
            except ValueError:
                flash('Format de date invalide.', 'danger')
                return redirect(url_for('admin.finance'))
        else:
            transaction_date = datetime.utcnow().date()

        cat_id = None
        if category_id and category_id.isdigit():
            cat = FinanceCategory.query.get(int(category_id))
            if cat:
                cat_id = cat.id

        transaction = FinanceTransaction(
            type=t_type,
            category_id=cat_id,
            amount=amount,
            currency=currency,
            description=description,
            source=source if source else None,
            reference=reference if reference else None,
            transaction_date=transaction_date,
            created_by=session.get('user_id')
        )
        db.session.add(transaction)
        db.session.commit()

        flash(f'Transaction de {amount:.2f} {currency} enregistrée.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur création transaction: {str(e)}")
        flash('Erreur lors de l\'enregistrement.', 'danger')
    return redirect(url_for('admin.finance'))


@admin_bp.route('/finance/transaction/<int:tid>/delete', methods=['POST'])
@admin_required
def delete_transaction(tid):
    try:
        transaction = FinanceTransaction.query.get_or_404(tid)
        db.session.delete(transaction)
        db.session.commit()
        flash('Transaction supprimée.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur lors de la suppression.', 'danger')
    return redirect(url_for('admin.finance'))


@admin_bp.route('/finance/category/create', methods=['POST'])
@admin_required
def create_finance_category():
    try:
        name = request.form.get('name', '').strip()
        cat_type = request.form.get('type', '').strip()

        if not name or cat_type not in ('income', 'expense'):
            flash('Nom et type requis.', 'danger')
            return redirect(url_for('admin.finance'))

        if len(name) > 100:
            flash('Nom trop long.', 'danger')
            return redirect(url_for('admin.finance'))

        if FinanceCategory.query.filter_by(name=name, type=cat_type).first():
            flash('Cette catégorie existe déjà.', 'danger')
            return redirect(url_for('admin.finance'))

        category = FinanceCategory(name=name, type=cat_type)
        db.session.add(category)
        db.session.commit()
        flash('Catégorie créée.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur.', 'danger')
    return redirect(url_for('admin.finance'))


@admin_bp.route('/finance/category/<int:cid>/delete', methods=['POST'])
@admin_required
def delete_finance_category(cid):
    try:
        category = FinanceCategory.query.get_or_404(cid)
        FinanceTransaction.query.filter_by(category_id=cid).update({'category_id': None})
        db.session.delete(category)
        db.session.commit()
        flash('Catégorie supprimée.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur.', 'danger')
    return redirect(url_for('admin.finance'))


# ============================================================
# GESTION DES SONDAGES
# ============================================================

@admin_bp.route('/polls')
@admin_required
def polls_list():
    try:
        polls_data = Poll.query.order_by(Poll.created_at.desc()).all()
        return render_template('admin/polls.html', polls=polls_data)
    except Exception as e:
        current_app.logger.error(f"Erreur liste polls: {str(e)}")
        current_app.logger.exception('Erreur admin sondages')
        flash(f'Erreur: {str(e)}', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/polls/create', methods=['POST'])
@admin_required
def create_poll():
    try:
        question = request.form.get('question', '').strip()
        description = request.form.get('description', '').strip()
        author_name = request.form.get('author_name', '').strip()
        is_active = request.form.get('is_active') == 'on'
        option_texts = request.form.getlist('options[]')

        if not question:
            flash('La question est requise.', 'danger')
            return redirect(url_for('admin.polls_list'))

        if len(question) > 300:
            flash('Question trop longue (max 300 caractères).', 'danger')
            return redirect(url_for('admin.polls_list'))

        if description and len(description) > 1000:
            flash('Description trop longue (max 1000 caractères).', 'danger')
            return redirect(url_for('admin.polls_list'))

        if author_name and len(author_name) > 100:
            flash('Nom de l\'auteur trop long (max 100 caractères).', 'danger')
            return redirect(url_for('admin.polls_list'))

        options = [o.strip() for o in option_texts if o and o.strip()]

        if len(options) < 2:
            flash('Au moins 2 options sont requises.', 'danger')
            return redirect(url_for('admin.polls_list'))

        if len(options) > 30:
            flash('Maximum 30 options.', 'danger')
            return redirect(url_for('admin.polls_list'))

        for opt in options:
            if len(opt) > 200:
                flash('Une option dépasse 200 caractères.', 'danger')
                return redirect(url_for('admin.polls_list'))

        poll = Poll(
            question=question,
            description=description if description else None,
            author_name=author_name if author_name else None,
            is_active=is_active
        )
        db.session.add(poll)
        db.session.flush()

        for i, opt_text in enumerate(options):
            option = PollOption(
                poll_id=poll.id,
                text=opt_text,
                display_order=i
            )
            db.session.add(option)

        db.session.commit()
        flash(f'Sondage créé avec {len(options)} options.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur création poll: {str(e)}")
        current_app.logger.exception('Erreur création sondage')
        flash(f'Erreur: {str(e)}', 'danger')
    return redirect(url_for('admin.polls_list'))


@admin_bp.route('/polls/<int:poll_id>/delete', methods=['POST'])
@admin_required
def delete_poll(poll_id):
    try:
        poll = Poll.query.get_or_404(poll_id)
        db.session.delete(poll)
        db.session.commit()
        flash('Sondage supprimé.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression poll: {str(e)}")
        flash('Erreur lors de la suppression.', 'danger')
    return redirect(url_for('admin.polls_list'))


@admin_bp.route('/polls/<int:poll_id>/toggle-active', methods=['POST'])
@admin_required
def toggle_poll_active(poll_id):
    try:
        poll = Poll.query.get_or_404(poll_id)
        poll.is_active = not poll.is_active
        db.session.commit()
        status = "activé" if poll.is_active else "désactivé"
        flash(f'Sondage {status}.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur toggle poll: {str(e)}")
        flash('Erreur lors du changement de statut.', 'danger')
    return redirect(url_for('admin.polls_list'))


# ============================================================
# GESTION DES VOTES PUBLICS
# ============================================================

@admin_bp.route('/votes')
@admin_required
def votes_dashboard():
    try:
        config = VoteConfig.query.first()
        if not config:
            config = VoteConfig(mode="PER_SESSION", is_enabled=True)
            db.session.add(config)
            db.session.commit()

        edition = request.args.get('edition', '4e')
        sessions = VoteSession.query.order_by(VoteSession.number).all()

        current_session = None
        if config.mode == 'PER_SESSION' and sessions:
            session_id = request.args.get('session_id', type=int)
            if session_id:
                current_session = VoteSession.query.get(session_id)
            if not current_session:
                current_session = sessions[0]

        if config.mode == 'GLOBAL':
            vote_query = PublicVote.query.filter_by(mode='GLOBAL', edition=edition)
        else:
            if current_session:
                vote_query = PublicVote.query.filter_by(session_id=current_session.id)
            else:
                vote_query = PublicVote.query.filter_by(id=-1)

        results_raw = db.session.query(
            PublicVote.artist_id,
            func.count(PublicVote.id).label('votes')
        )

        if config.mode == 'GLOBAL':
            results_raw = results_raw.filter(
                PublicVote.mode == 'GLOBAL', PublicVote.edition == edition
            )
        else:
            if current_session:
                results_raw = results_raw.filter(PublicVote.session_id == current_session.id)
            else:
                results_raw = results_raw.filter(PublicVote.id == -1)

        results_raw = results_raw.group_by(PublicVote.artist_id).order_by(
            func.count(PublicVote.id).desc()
        ).all()

        total_votes = sum(r.votes for r in results_raw)

        results = []
        for artist_id, votes in results_raw:
            artist = Artist.query.get(artist_id)
            if artist:
                results.append({
                    'artist': artist,
                    'votes': votes,
                    'percentage': round((votes / total_votes * 100), 1) if total_votes > 0 else 0
                })

        voters = vote_query.order_by(PublicVote.created_at.desc()).all()

        return render_template('admin/votes.html',
                             config=config,
                             sessions=sessions,
                             current_session=current_session,
                             results=results,
                             voters=voters,
                             total_votes=total_votes,
                             edition=edition)
    except Exception as e:
        current_app.logger.error(f"Erreur votes dashboard: {str(e)}")
        current_app.logger.exception('Erreur votes dashboard')
        flash(f'Erreur: {str(e)}', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/votes/config', methods=['POST'])
@admin_required
def update_vote_config():
    try:
        config = VoteConfig.query.first()
        if not config:
            config = VoteConfig()
            db.session.add(config)

        new_mode = request.form.get('mode', 'PER_SESSION').strip()
        if new_mode not in ('GLOBAL', 'PER_SESSION'):
            flash('Mode invalide.', 'danger')
            return redirect(url_for('admin.votes_dashboard'))

        config.mode = new_mode
        config.is_enabled = request.form.get('is_enabled') == 'on'

        closed_message = request.form.get('closed_message', '').strip()
        if closed_message:
            config.closed_message = closed_message[:300]

        db.session.commit()
        flash(f'Mode de vote: {new_mode}.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur update vote config: {str(e)}")
        flash('Erreur.', 'danger')
    return redirect(url_for('admin.votes_dashboard'))


@admin_bp.route('/votes/sessions/create', methods=['POST'])
@admin_required
def create_vote_session():
    try:
        number_str = request.form.get('number', '').strip()
        title = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        is_open = request.form.get('is_open') == 'on'

        if not number_str or not title:
            flash('Numéro et titre requis.', 'danger')
            return redirect(url_for('admin.votes_dashboard'))

        try:
            number = int(number_str)
            if number < 1 or number > 20:
                raise ValueError
        except ValueError:
            flash('Numéro invalide (1 à 20).', 'danger')
            return redirect(url_for('admin.votes_dashboard'))

        if len(title) > 150:
            flash('Titre trop long.', 'danger')
            return redirect(url_for('admin.votes_dashboard'))

        if VoteSession.query.filter_by(number=number).first():
            flash(f'La soirée {number} existe déjà.', 'danger')
            return redirect(url_for('admin.votes_dashboard'))

        session_obj = VoteSession(
            number=number,
            title=title,
            description=description if description else None,
            is_open=is_open
        )
        db.session.add(session_obj)
        db.session.commit()
        flash(f'Soirée "{title}" créée.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erreur: {str(e)}', 'danger')
    return redirect(url_for('admin.votes_dashboard'))


@admin_bp.route('/votes/sessions/<int:session_id>/toggle', methods=['POST'])
@admin_required
def toggle_vote_session(session_id):
    try:
        session_obj = VoteSession.query.get_or_404(session_id)
        session_obj.is_open = not session_obj.is_open

        closed_message = request.form.get('closed_message', '').strip()
        if closed_message:
            session_obj.closed_message = closed_message[:300]

        db.session.commit()
        status = "ouvert" if session_obj.is_open else "fermé"
        flash(f'Vote de la soirée {session_obj.number} {status}.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur.', 'danger')
    return redirect(url_for('admin.votes_dashboard', session_id=session_id))


@admin_bp.route('/votes/sessions/<int:session_id>/delete', methods=['POST'])
@admin_required
def delete_vote_session(session_id):
    try:
        session_obj = VoteSession.query.get_or_404(session_id)
        number = session_obj.number
        db.session.delete(session_obj)
        db.session.commit()
        flash(f'Soirée {number} supprimée.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur.', 'danger')
    return redirect(url_for('admin.votes_dashboard'))


@admin_bp.route('/votes/<int:vote_id>/delete', methods=['POST'])
@admin_required
def delete_vote(vote_id):
    try:
        vote_obj = PublicVote.query.get_or_404(vote_id)
        db.session.delete(vote_obj)
        db.session.commit()
        flash('Vote supprimé.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Erreur.', 'danger')
    return redirect(url_for('admin.votes_dashboard'))


@admin_bp.route('/votes/export')
@admin_required
def export_votes():
    try:
        import csv
        from io import StringIO
        from flask import Response

        config = VoteConfig.query.first()
        edition = request.args.get('edition', '4e')

        if config.mode == 'GLOBAL':
            votes_list = PublicVote.query.filter_by(
                mode='GLOBAL', edition=edition
            ).order_by(PublicVote.created_at.desc()).all()
            filename = f'votes_global_{edition}.csv'
        else:
            session_id = request.args.get('session_id', type=int)
            if not session_id:
                flash('Sélectionnez une soirée.', 'danger')
                return redirect(url_for('admin.votes_dashboard'))
            votes_list = PublicVote.query.filter_by(
                session_id=session_id
            ).order_by(PublicVote.created_at.desc()).all()
            session_obj = VoteSession.query.get(session_id)
            filename = f'votes_soiree_{session_obj.number}.csv'

        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(['Date', 'Prénom', 'Nom', 'Code artiste', 'Artiste'])

        for v in votes_list:
            writer.writerow([
                v.created_at.strftime('%d/%m/%Y %H:%M'),
                v.voter_first_name,
                v.voter_last_name,
                v.artist.code,
                v.artist.user.full_name()
            ])

        output.seek(0)
        return Response(
            output.getvalue(),
            mimetype='text/csv; charset=utf-8',
            headers={'Content-Disposition': f'attachment; filename={filename}'}
        )
    except Exception as e:
        current_app.logger.error(f"Erreur export: {str(e)}")
        flash('Erreur lors de l\'export.', 'danger')
        return redirect(url_for('admin.votes_dashboard'))


# ═══════════════════════════════════════════════════════════
# NOTES DÉTAILLÉES
# ═══════════════════════════════════════════════════════════

@admin_bp.route('/scores')
@admin_required
@rate_limit(limit_per_minute=120)
def scores():
    try:
        sessions = CompetitionSession.query.order_by(CompetitionSession.number).all()

        if not sessions:
            return render_template(
                'admin/scores.html',
                sessions=[],
                current_session=None,
                matrix=None,
                now=datetime.utcnow(),
            )

        session_id = request.args.get('session_id', type=int)
        valid_ids = [s.id for s in sessions]
        if session_id is None or session_id not in valid_ids:
            session_id = sessions[0].id

        current_session = next(
            (s for s in sessions if s.id == session_id), None
        )

        matrix = get_matrix_for_session(current_session.id)

        return render_template(
            'admin/scores.html',
            sessions=sessions,
            current_session=current_session,
            matrix=matrix,
            now=datetime.utcnow(),
        )
    except Exception as e:
        current_app.logger.error(f"Erreur admin.scores: {e}")
        current_app.logger.exception("Détail")
        flash('Erreur lors du chargement des notes.', 'danger')
        return redirect(url_for('admin.dashboard'))


# ═══════════════════════════════════════════════════════════
# CLASSEMENT GLOBAL
# ═══════════════════════════════════════════════════════════

@admin_bp.route('/ranking')
@admin_required
@rate_limit(limit_per_minute=120)
def ranking():
    try:
        session_id = request.args.get('session_id', type=int)
        include_eliminated = request.args.get('eliminated', '1') == '1'

        sessions = get_sessions_for_ranking()
        session_obj = None
        if session_id is not None:
            session_obj = CompetitionSession.query.get(session_id)

        entries = compute_ranking(
            session_id=session_obj.id if session_obj else None,
            include_eliminated=include_eliminated,
            include_details=True,
        )

        for i, e in enumerate(entries, start=1):
            e.rank = i

        stats = {
            'total_artists': len(entries),
            'total_scores': sum(e.scores_count for e in entries),
            'sessions_count': len(sessions),
            'eliminated_count': sum(1 for e in entries if e.competition_status == 'ELIMINATED'),
        }

        return render_template(
            'admin/ranking.html',
            entries=entries,
            sessions=sessions,
            current_session=session_obj,
            include_eliminated=include_eliminated,
            stats=stats,
            now=datetime.utcnow(),
        )
    except Exception as e:
        current_app.logger.error(f"Erreur admin.ranking: {e}")
        current_app.logger.exception("Détail")
        flash('Erreur lors du chargement du classement.', 'danger')
        return redirect(url_for('admin.dashboard'))
    

# ═══════════════════════════════════════════════════════════
# GESTION DES OBSERVATEURS
# ═══════════════════════════════════════════════════════════

from app.models import ObserverPermission


@admin_bp.route('/observers')
@admin_required
def observers():
    """Liste des observateurs avec leurs permissions."""
    try:
        observers_list = (
            User.query
            .filter_by(role='observer')
            .order_by(User.last_name, User.first_name)
            .all()
        )
        return render_template(
            'admin/observers.html',
            observers=observers_list,
            now=datetime.utcnow(),
        )
    except Exception as e:
        current_app.logger.error(f"Erreur liste observers: {e}")
        flash('Erreur lors du chargement des observateurs.', 'danger')
        return redirect(url_for('admin.dashboard'))


@admin_bp.route('/observers/create', methods=['GET', 'POST'])
@admin_required
def create_observer():
    """Créer un nouvel observateur + ses permissions."""
    if request.method == 'POST':
        try:
            first_name = request.form.get('first_name', '').strip()
            last_name = request.form.get('last_name', '').strip()
            email = request.form.get('email', '').strip()
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()

            # Validation basique
            if not all([first_name, last_name, email, username, password]):
                flash('Tous les champs sont requis.', 'danger')
                return render_template('admin/observer_form.html', observer=None)

            try:
                email = validate_email(email, check_deliverability=False).normalized
            except EmailNotValidError:
                flash('Email invalide.', 'danger')
                return render_template('admin/observer_form.html', observer=None)

            if any(len(v) > limit for v, limit in [
                (first_name, 100), (last_name, 100), (email, 255), (username, 100)
            ]):
                flash('Un ou plusieurs champs sont trop longs.', 'danger')
                return render_template('admin/observer_form.html', observer=None)

            if User.query.filter_by(email=email).first():
                flash('Cet email est déjà utilisé.', 'danger')
                return render_template('admin/observer_form.html', observer=None)

            if User.query.filter_by(username=username).first():
                flash('Ce nom d\'utilisateur est déjà utilisé.', 'danger')
                return render_template('admin/observer_form.html', observer=None)

            if len(password) < 8:
                flash('Le mot de passe doit contenir au moins 8 caractères.', 'danger')
                return render_template('admin/observer_form.html', observer=None)

            # Créer l'utilisateur
            user = User(
                first_name=first_name,
                last_name=last_name,
                email=email,
                username=username,
                role='observer',
                account_status='ACTIVE',
            )
            user.set_password(password)
            db.session.add(user)
            db.session.flush()

            # Créer les permissions
            perm = ObserverPermission(
                user_id=user.id,
                artists=request.form.get('perm_artists') == 'on',
                juries=request.form.get('perm_juries') == 'on',
                ranking=request.form.get('perm_ranking') == 'on',
                votes=request.form.get('perm_votes') == 'on',
                polls=request.form.get('perm_polls') == 'on',
                finance=request.form.get('perm_finance') == 'on',
                sponsors=request.form.get('perm_sponsors') == 'on',
                lyrics=request.form.get('perm_lyrics') == 'on',
                moments=request.form.get('perm_moments') == 'on',
                messages=request.form.get('perm_messages') == 'on',
            )
            db.session.add(perm)
            db.session.commit()

            flash(f'Observateur {user.full_name()} créé avec succès.', 'success')
            return redirect(url_for('admin.observers'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erreur création observateur: {e}")
            current_app.logger.exception("Détail")
            flash('Une erreur interne est survenue.', 'danger')

    return render_template('admin/observer_form.html', observer=None)


@admin_bp.route('/observers/<int:user_id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_observer(user_id):
    """Modifier un observateur + ses permissions."""
    user = User.query.filter_by(id=user_id, role='observer').first_or_404()
    perm = user.observer_permission

    if not perm:
        perm = ObserverPermission(user_id=user.id)
        db.session.add(perm)
        db.session.commit()

    if request.method == 'POST':
        try:
            first_name = request.form.get('first_name', '').strip()
            last_name = request.form.get('last_name', '').strip()
            email = request.form.get('email', '').strip()
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()

            if not all([first_name, last_name, email, username]):
                flash('Tous les champs obligatoires sont requis.', 'danger')
                return render_template('admin/observer_form.html', observer=user)

            try:
                email = validate_email(email, check_deliverability=False).normalized
            except EmailNotValidError:
                flash('Email invalide.', 'danger')
                return render_template('admin/observer_form.html', observer=user)

            if any(len(v) > limit for v, limit in [
                (first_name, 100), (last_name, 100), (email, 255), (username, 100)
            ]):
                flash('Un ou plusieurs champs sont trop longs.', 'danger')
                return render_template('admin/observer_form.html', observer=user)

            # Vérifier unicité (sauf soi-même)
            if User.query.filter(User.email == email, User.id != user.id).first():
                flash('Cet email est déjà utilisé.', 'danger')
                return render_template('admin/observer_form.html', observer=user)

            if User.query.filter(User.username == username, User.id != user.id).first():
                flash('Ce nom d\'utilisateur est déjà utilisé.', 'danger')
                return render_template('admin/observer_form.html', observer=user)

            # Mise à jour
            user.first_name = first_name
            user.last_name = last_name
            user.email = email
            user.username = username

            if password:
                if len(password) < 8:
                    flash('Le mot de passe doit contenir au moins 8 caractères.', 'danger')
                    return render_template('admin/observer_form.html', observer=user)
                user.set_password(password)

            # Mise à jour permissions
            perm.artists = request.form.get('perm_artists') == 'on'
            perm.juries = request.form.get('perm_juries') == 'on'
            perm.ranking = request.form.get('perm_ranking') == 'on'
            perm.votes = request.form.get('perm_votes') == 'on'
            perm.polls = request.form.get('perm_polls') == 'on'
            perm.finance = request.form.get('perm_finance') == 'on'
            perm.sponsors = request.form.get('perm_sponsors') == 'on'
            perm.lyrics = request.form.get('perm_lyrics') == 'on'
            perm.moments = request.form.get('perm_moments') == 'on'
            perm.messages = request.form.get('perm_messages') == 'on'

            db.session.commit()
            flash('Observateur mis à jour avec succès.', 'success')
            return redirect(url_for('admin.observers'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erreur modification observateur: {e}")
            current_app.logger.exception("Détail")
            flash('Une erreur interne est survenue.', 'danger')

    return render_template('admin/observer_form.html', observer=user)


@admin_bp.route('/observers/<int:user_id>/toggle-status', methods=['POST'])
@admin_required
def toggle_observer_status(user_id):
    """Activer/désactiver un observateur."""
    try:
        user = User.query.filter_by(id=user_id, role='observer').first_or_404()

        if user.account_status == 'ACTIVE':
            user.account_status = 'INACTIVE'
            flash(f'{user.full_name()} désactivé.', 'info')
        else:
            user.account_status = 'ACTIVE'
            flash(f'{user.full_name()} activé.', 'success')

        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur toggle observer: {e}")
        flash('Erreur lors de la modification du statut.', 'danger')
    return redirect(url_for('admin.observers'))


@admin_bp.route('/observers/<int:user_id>/delete', methods=['POST'])
@admin_required
def delete_observer(user_id):
    """Supprimer un observateur et ses permissions."""
    try:
        user = User.query.filter_by(id=user_id, role='observer').first_or_404()
        full_name = user.full_name()
        db.session.delete(user)
        db.session.commit()
        flash(f'Observateur {full_name} supprimé.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression observateur: {e}")
        flash('Erreur lors de la suppression.', 'danger')
    return redirect(url_for('admin.observers'))

# ═══════════════════════════════════════════════════════════
# CONFIGURATION DU VOTE — VERSION COMPLÈTE
# ═══════════════════════════════════════════════════════════

@admin_bp.route('/votes/settings', methods=['GET', 'POST'])
@admin_required
def vote_settings():
    """Configuration complète du vote public."""
    try:
        config = VoteConfig.query.first()
        if not config:
            config = VoteConfig()
            db.session.add(config)
            db.session.commit()

        if request.method == 'POST':
            # ─── Mode ───
            new_mode = request.form.get('mode', 'PER_SESSION').strip()
            if new_mode in ('GLOBAL', 'PER_SESSION'):
                config.mode = new_mode

            config.is_enabled = request.form.get('is_enabled') == 'on'
            config.closed_message = request.form.get('closed_message', '').strip()[:300]

            # ─── Personnalisation ───
            config.title = request.form.get('title', '').strip()[:200] or 'Qui va gagner cette édition ?'
            config.subtitle = request.form.get('subtitle', '').strip()[:300] or 'Votez pour votre artiste préféré'
            config.cta_text = request.form.get('cta_text', '').strip()[:100] or 'Voter pour cet artiste'
            config.primary_color = request.form.get('primary_color', '#facc15').strip()[:20]

            # ─── Hero image upload ───
            if 'hero_image' in request.files and request.files['hero_image'].filename:
                try:
                    if config.hero_image:
                        delete_uploaded_file(config.hero_image, 'votes')
                    new_img = save_uploaded_file(request.files['hero_image'], 'votes')
                    if new_img:
                        config.hero_image = new_img
                except ValueError as e:
                    flash(f'Erreur image: {str(e)}', 'danger')

            if request.form.get('remove_hero_image') == 'on' and config.hero_image:
                delete_uploaded_file(config.hero_image, 'votes')
                config.hero_image = None

            # ─── Affichage ───
            config.show_results_live = request.form.get('show_results_live') == 'on'
            config.show_vote_counts = request.form.get('show_vote_counts') == 'on'
            config.show_percentages = request.form.get('show_percentages') == 'on'
            config.show_progress_bars = request.form.get('show_progress_bars') == 'on'
            config.show_ranking_badge = request.form.get('show_ranking_badge') == 'on'

            # ─── Validation ───
            config.require_first_name = request.form.get('require_first_name') == 'on'
            config.require_last_name = request.form.get('require_last_name') == 'on'

            try:
                max_votes = int(request.form.get('max_votes_per_session', 1))
                config.max_votes_per_session = max(1, min(10, max_votes))
            except (ValueError, TypeError):
                config.max_votes_per_session = 1

            db.session.commit()
            flash('Configuration du vote mise à jour.', 'success')
            return redirect(url_for('admin.vote_settings'))

        return render_template('admin/vote_settings.html', config=config, now=datetime.utcnow())

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur vote settings: {str(e)}")
        current_app.logger.exception("Détail")
        flash('Erreur lors du chargement.', 'danger')
        return redirect(url_for('admin.votes_dashboard'))

# ═══════════════════════════════════════════════════════════
# GESTION DES COMMENTAIRES DES JURYS
# ═══════════════════════════════════════════════════════════

@admin_bp.route('/comments')
@admin_required
@rate_limit(limit_per_minute=120)
def comments():
    """Vue globale de tous les commentaires laissés par les jurys."""
    try:
        # Pagination pour éviter de surcharger la page
        page = request.args.get('page', 1, type=int)
        
        # Récupération des commentaires avec les relations (jury, artiste, session)
        pagination = (
            Comment.query
            .join(User, Comment.jury_id == User.id)
            .join(Artist, Comment.artist_id == Artist.id)
            .join(CompetitionSession, Comment.session_id == CompetitionSession.id)
            .order_by(Comment.created_at.desc())
            .paginate(page=page, per_page=30, error_out=False)
        )

        return render_template(
            'admin/comments.html',
            comments=pagination.items,
            pagination=pagination,
            now=datetime.utcnow(),
        )
    except Exception as e:
        current_app.logger.error(f"Erreur admin.comments: {e}")
        flash("Erreur lors du chargement des commentaires.", "danger")
        return redirect(url_for('admin.dashboard'))

@admin_bp.route('/analytics')
@admin_required
def analytics():
    """Statistiques de fréquentation du site."""
    try:
        from app.models import VisitorLog
        from datetime import datetime, timedelta
        from sqlalchemy import func, distinct

        thirty_days_ago = datetime.utcnow() - timedelta(days=30)

        total_pageviews = VisitorLog.query.filter(VisitorLog.timestamp >= thirty_days_ago).count()
        unique_visitors = db.session.query(func.count(distinct(VisitorLog.visitor_id)))\
            .filter(VisitorLog.timestamp >= thirty_days_ago).scalar() or 0
        total_sessions = db.session.query(func.count(distinct(VisitorLog.session_id)))\
            .filter(VisitorLog.timestamp >= thirty_days_ago).scalar() or 0
        
        subq = db.session.query(VisitorLog.session_id)\
            .filter(VisitorLog.timestamp >= thirty_days_ago)\
            .group_by(VisitorLog.session_id)\
            .having(func.count(VisitorLog.id) == 1).subquery()
        sessions_with_one_view = db.session.query(subq).count()
        bounce_rate = round((sessions_with_one_view / total_sessions * 100), 1) if total_sessions > 0 else 0.0

        five_mins_ago = datetime.utcnow() - timedelta(minutes=5)
        active_users = db.session.query(func.count(distinct(VisitorLog.visitor_id)))\
            .filter(VisitorLog.timestamp >= five_mins_ago).scalar() or 0

        # ✅ CORRECTION ICI : On convertit les objets Row en simples tuples
        top_pages_raw = db.session.query(
            VisitorLog.path, func.count(VisitorLog.id).label('views')
        ).filter(VisitorLog.timestamp >= thirty_days_ago)\
         .group_by(VisitorLog.path).order_by(func.count(VisitorLog.id).desc()).limit(5).all()
        top_pages = [(row[0], row[1]) for row in top_pages_raw]

        devices_raw = db.session.query(
            VisitorLog.device_type, func.count(VisitorLog.id)
        ).filter(VisitorLog.timestamp >= thirty_days_ago)\
         .group_by(VisitorLog.device_type).all()
        devices = [(row[0], row[1]) for row in devices_raw]

        sources_raw = db.session.query(
            VisitorLog.referrer, func.count(VisitorLog.id)
        ).filter(VisitorLog.timestamp >= thirty_days_ago)\
         .group_by(VisitorLog.referrer).order_by(func.count(VisitorLog.id).desc()).limit(5).all()
        sources = [(row[0], row[1]) for row in sources_raw]

        if not devices:
            devices = [('Desktop', 0)]

        return render_template(
            'admin/analytics.html',
            total_pageviews=total_pageviews,
            unique_visitors=unique_visitors,
            total_sessions=total_sessions,
            bounce_rate=bounce_rate,
            active_users=active_users,
            top_pages=top_pages,
            devices=devices,
            sources=sources,
            now=datetime.utcnow()
        )
    except Exception as e:
        current_app.logger.error(f"Erreur analytics: {str(e)}")
        flash(f"Erreur: {str(e)}", "danger")
        return redirect(url_for('admin.dashboard'))
    # ═══════════════════════════════════════════════════════════
# CORRECTION MANUELLE DES SCORES (ADMIN OVERRIDE)
# ═══════════════════════════════════════════════════════════

@admin_bp.route('/scores/correct', methods=['GET', 'POST'])
@admin_required
def correct_scores():
    """Permet à l'admin de corriger manuellement 3 critères pour un artiste."""
    if request.method == 'POST':
        try:
            artist_id = request.form.get('artist_id')
            session_id = request.form.get('session_id')
            criterion_ids = request.form.getlist('criterion_id[]')
            scores = request.form.getlist('score[]')

            if not artist_id or not session_id:
                flash("Artiste et Session requis.", "danger")
                return redirect(url_for('admin.correct_scores'))

            admin_user = db.session.get(User, session['user_id'])

            for crit_id, score_val in zip(criterion_ids, scores):
                if not crit_id or score_val == '':
                    continue
                
                score_float = float(score_val)
                if score_float < 0 or score_float > 10:
                    flash("Les notes doivent être entre 0 et 10.", "danger")
                    return redirect(url_for('admin.correct_scores'))

                # Vérifier si le score existe déjà
                existing_score = Score.query.filter_by(
                    artist_id=artist_id,
                    session_id=session_id,
                    criterion_id=crit_id,
                    evaluator_id=admin_user.id
                ).first()

                if existing_score:
                    existing_score.score = score_float
                    existing_score.updated_at = datetime.utcnow()
                else:
                    new_score = Score(
                        artist_id=artist_id,
                        session_id=session_id,
                        criterion_id=crit_id,
                        evaluator_id=admin_user.id,
                        score=score_float
                    )
                    db.session.add(new_score)

            db.session.commit()
            invalidate_ranking_cache()
            flash("Notes corrigées avec succès !", "success")
            return redirect(url_for('admin.correct_scores'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erreur correction scores: {e}")
            flash("Erreur lors de la correction.", "danger")

    # GET : Afficher le formulaire
    sessions = CompetitionSession.query.order_by(CompetitionSession.number).all()
    artists = Artist.query.order_by(Artist.code).all()
    criteria = Criterion.query.all()

    return render_template(
        'admin/correct_scores.html',
        sessions=sessions,
        artists=artists,
        criteria=criteria,
        now=datetime.utcnow()
    )

# ... (Anlè a rete menm jan an: enpòtasyon, dashboard, artistes, juries, criteria) ...

# ============================================================
# GESTION DES DIMANCHES (AK KONT A REBOURS AK PDF)
# ============================================================
@admin_bp.route('/sundays/<int:session_id>/set-countdown', methods=['POST'])
@admin_required
def set_countdown(session_id):
    session_obj = CompetitionSession.query.get_or_404(session_id)
    date_str = request.form.get('publish_date')
    
    if date_str:
        try:
            session_obj.results_publish_at = datetime.strptime(date_str, '%Y-%m-%dT%H:%M')
            session_obj.results_published = False
            db.session.commit()
            flash(f"Kont à rebours lanse pou Dimanch {session_obj.number}!", "success")
        except ValueError:
            flash("Fòma dat la pa bon.", "danger")
            
    return redirect(url_for('admin.sundays'))


@admin_bp.route('/sundays/<int:session_id>/report')
@admin_required
def sunday_report(session_id):
    try:
        from xhtml2pdf import pisa
        import io
        from flask import make_response

        session_obj = CompetitionSession.query.get_or_404(session_id)
        
        # Klasman Dimanch
        sunday_scores = db.session.query(Artist, func.sum(Score.score).label('total')).join(Score).filter(
            Score.session_id == session_id
        ).group_by(Artist.id).order_by(func.sum(Score.score).desc()).all()
        
        # Klasman Global (Sware ki COMPLETED)
        completed_sessions = CompetitionSession.query.filter_by(status='COMPLETED').all()
        global_scores = []
        for a in Artist.query.filter_by(competition_status='ACTIVE').all():
            t = 0
            for s in completed_sessions:
                scores = Score.query.filter_by(artist_id=a.id, session_id=s.id).all()
                if scores and len(scores) == 10:
                    t += sum(sc.score for sc in scores)
            if t > 0: global_scores.append({'artist': a, 'total': t})
        global_scores.sort(key=lambda x: x['total'], reverse=True)

        # Kòmantè Jiri yo
        comments = Comment.query.filter_by(session_id=session_id).all()
        
        # Jenere HTML
        html = render_template(
            'admin/pdf_report.html', 
            session=session_obj, 
            sunday_scores=sunday_scores, 
            global_scores=global_scores,
            comments=comments
        )
        
        # Jenere PDF ak Encoding UTF-8
        result = io.BytesIO()
        pdf = pisa.CreatePDF(io.BytesIO(html.encode("UTF-8")), dest=result, encoding='utf-8')
        
        if pdf.err:
            current_app.logger.error(f"Erreur Pisa: {pdf.err}")
            flash("Erreur de génération du PDF. Vérifiez les données.", "danger")
            return redirect(url_for('admin.sundays'))
            
        response = make_response(result.getvalue())
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'attachment; filename="Rapport_Dimanche_{session_obj.number}.pdf"'
        return response
        
    except Exception as e:
        current_app.logger.error(f"Erreur sunday_report: {str(e)}")
        flash(f"Erreur technique: {str(e)}", "danger")
        return redirect(url_for('admin.sundays'))
    # ============================================================
# KONTWÒL VIZIBILITE (MATRIX)
# ============================================================
# Nan app/admin_routes.py

@admin_bp.route('/visibility', methods=['GET', 'POST'])
@admin_required
def visibility_control():
    sessions = CompetitionSession.query.all()
    artists = Artist.query.order_by(Artist.code).all()
    
    if request.method == 'POST':
        viewer_id = request.form.get('viewer_id')
        session_id = request.form.get('session_id')
        allowed_targets = request.form.getlist('target_ids[]')
        
        if viewer_id and session_id:
            # Efase ansyen pèmisyon viewer sa a nan sesyon sa a
            ScoreVisibility.query.filter_by(viewer_artist_id=viewer_id, session_id=session_id).delete()
            
            # Ajoute nouvo pèmisyon yo
            for target_id in allowed_targets:
                vis = ScoreVisibility(
                    viewer_artist_id=viewer_id,
                    target_artist_id=target_id,
                    session_id=session_id
                )
                db.session.add(vis)
            db.session.commit()
            flash("Kontwòl vizibilite mete ajou ak siksè!", "success")
            return redirect(url_for('admin.visibility_control'))
            
    # ✅ Rekipere tout aksè ki deja bay yo pou n ka afiche yo
    active_visibilities = ScoreVisibility.query.order_by(ScoreVisibility.id.desc()).all()
            
    return render_template('admin/visibility.html', sessions=sessions, artists=artists, active_visibilities=active_visibilities)


# ✅ NOUVO WOUT POU EFASE YON AKSÈ
@admin_bp.route('/visibility/<int:vis_id>/delete', methods=['POST'])
@admin_required
def delete_visibility(vis_id):
    try:
        vis = ScoreVisibility.query.get_or_404(vis_id)
        db.session.delete(vis)
        db.session.commit()
        flash("Aksè a efase nèt.", "success")
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erreur suppression visibilité: {str(e)}")
        flash("Erreur pandan w ap efase aksè a.", "danger")
    return redirect(url_for('admin.visibility_control'))