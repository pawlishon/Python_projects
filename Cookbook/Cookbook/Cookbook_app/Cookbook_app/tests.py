from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse

from .models import Recipe
from .views import search_results


class SearchPaginationTests(TestCase):
    def setUp(self):
        self.request_factory = RequestFactory()
        Recipe.objects.bulk_create([
            Recipe(
                file=file_no,
                category='Dessert' if file_no <= 51 else 'Other',
                difficulty='Easy',
                ingredients='',
                preparation_time='',
                quantity='',
                tags='',
                title=f'Cake recipe {file_no}' if file_no <= 51 else 'Other recipe',
                total_time='',
                content='',
            )
            for file_no in range(1, 53)
        ])

    def search_context(self, params):
        request = self.request_factory.get(reverse('search_results'), params)
        with patch('Cookbook_app.views.render') as render:
            search_results(request)
        return render.call_args[0][2]

    def test_pagination_preserves_category_filter(self):
        context = self.search_context({'title': '', 'categorylist': 'Dessert'})
        pagination = render_to_string('pagination.html', context)

        self.assertIn('?title=&amp;categorylist=Dessert&amp;page=2', pagination)

        next_context = self.search_context(
            {'title': '', 'categorylist': 'Dessert', 'page': 2},
        )
        self.assertEqual(len(next_context['page_obj'].object_list), 1)

    def test_pagination_preserves_title_search(self):
        context = self.search_context({'title': 'Cake', 'categorylist': 'Dowolna'})
        pagination = render_to_string('pagination.html', context)

        self.assertIn('?title=Cake&amp;categorylist=Dowolna&amp;page=2', pagination)

        next_context = self.search_context(
            {'title': 'Cake', 'categorylist': 'Dowolna', 'page': 2},
        )
        self.assertEqual(len(next_context['page_obj'].object_list), 1)
