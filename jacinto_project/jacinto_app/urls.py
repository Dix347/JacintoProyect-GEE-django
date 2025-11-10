from django.urls import path
from . import views

urlpatterns = [
    path('analisis/', views.analysis_view, name='analysis'),
    path('predicciones/', views.predictions_view, name='predictions'),
    path('historial/', views.history_view, name='history'),
    path('download_pdf/', views.download_pdf_view,
 name='download_pdf'),
    path('detailed_data/<int:search_history_id>/', views.detailed_data_view, name='detailed_data'),
    path('clear_history/', views.clear_history, name='clear_history'),
    path('delete_analysis/<int:analysis_id>/', views.delete_analysis, name='delete_analysis'),
    # Dashboard administrador (solo staff)
    path('admin-dashboard/', views.admin_dashboard_view, name='admin_dashboard'),
    # APIs para dashboard admin
    path('api/admin/summary/', views.admin_dashboard_summary, name='admin_dashboard_summary'),
    # Endpoint para feedback de satisfacción
    path('api/feedback/<int:search_history_id>/', views.feedback_view, name='feedback'),
 ]
