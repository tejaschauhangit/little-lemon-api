from django.contrib.auth.models import Group, User
from django.core.cache import cache
from rest_framework.test import APITestCase

from .models import Cart, Category, MenuItem, Order


class MenuItemEndpointTests(APITestCase):
    def setUp(self):
        manager_group = Group.objects.create(name='Manager')
        self.manager = User.objects.create_user(username='manager', password='pass')
        self.manager.groups.add(manager_group)
        self.customer = User.objects.create_user(username='customer', password='pass')
        delivery_crew_group = Group.objects.create(name='Delivery crew')
        self.delivery_crew = User.objects.create_user(username='delivery', password='pass')
        self.delivery_crew.groups.add(delivery_crew_group)
        self.category = Category.objects.create(slug='mains', title='Mains')
        self.menu_item = MenuItem.objects.create(
            title='Pasta',
            price='12.50',
            featured=False,
            category=self.category,
        )

    def test_customer_can_list_retrieve_and_filter_menu_items(self):
        self.client.force_authenticate(self.customer)

        response = self.client.get('/api/menu-items?category=mains')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(len(response.data['results']), 1)

        response = self.client.get(f'/api/menu-items/{self.menu_item.pk}/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['title'], 'Pasta')

        response = self.client.get('/api/categories')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['slug'], 'mains')

        self.client.force_authenticate(self.delivery_crew)
        response = self.client.get('/api/menu-items')
        self.assertEqual(response.status_code, 200)

    def test_menu_items_support_search_ordering_and_pagination(self):
        self.client.force_authenticate(self.customer)
        for index in range(11):
            MenuItem.objects.create(
                title=f'Dish {index}',
                price=str(index + 1),
                featured=index % 2 == 0,
                category=self.category,
            )

        response = self.client.get('/api/menu-items?page_size=2&ordering=-price')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 12)
        self.assertEqual(len(response.data['results']), 2)
        self.assertGreater(
            response.data['results'][0]['price'],
            response.data['results'][1]['price'],
        )

        response = self.client.get('/api/menu-items?search=Dish')
        self.assertEqual(response.data['count'], 11)

        response = self.client.get('/api/menu-items?min_price=10&max_price=11')
        self.assertEqual(response.data['count'], 2)

    def test_customer_cannot_modify_menu_items_or_create_categories(self):
        self.client.force_authenticate(self.customer)
        menu_item_url = f'/api/menu-items/{self.menu_item.pk}'
        menu_item_data = {
            'title': 'Updated pasta',
            'price': '13.50',
            'featured': True,
            'category': self.category.pk,
        }

        responses = [
            self.client.post('/api/menu-items', menu_item_data),
            self.client.post(menu_item_url, menu_item_data),
            self.client.put(menu_item_url, menu_item_data),
            self.client.patch(menu_item_url, {'title': 'Updated pasta'}),
            self.client.delete(menu_item_url),
            self.client.post('/api/categories', {'slug': 'desserts', 'title': 'Desserts'}),
        ]
        self.assertTrue(all(response.status_code == 403 for response in responses))
        self.menu_item.refresh_from_db()
        self.assertEqual(self.menu_item.title, 'Pasta')

    def test_manager_can_create_update_and_delete_menu_items_and_create_categories(self):
        self.client.force_authenticate(self.manager)
        menu_item_data = {
            'title': 'Soup',
            'price': '8.00',
            'featured': False,
            'category': self.category.pk,
        }

        response = self.client.post('/api/menu-items', menu_item_data)
        self.assertEqual(response.status_code, 201)
        menu_item_url = f"/api/menu-items/{response.data['id']}"

        response = self.client.put(menu_item_url, menu_item_data)
        self.assertEqual(response.status_code, 200)

        response = self.client.patch(menu_item_url, {'featured': True})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['featured'])

        response = self.client.delete(menu_item_url)
        self.assertEqual(response.status_code, 204)

        response = self.client.post(
            '/api/categories',
            {'slug': 'desserts', 'title': 'Desserts'},
        )
        self.assertEqual(response.status_code, 201)


class GroupManagementEndpointTests(APITestCase):
    def setUp(self):
        manager_group = Group.objects.create(name='Manager')
        self.manager = User.objects.create_user(username='manager', password='pass')
        self.manager.groups.add(manager_group)
        self.user = User.objects.create_user(username='new-user', password='pass')

    def test_manager_can_assign_and_remove_group_members(self):
        self.client.force_authenticate(self.manager)

        response = self.client.get('/api/groups/manager/users')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([user['id'] for user in response.data], [self.manager.pk])

        response = self.client.post(
            '/api/groups/manager/users',
            {'user_id': self.user.pk},
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(self.user.groups.filter(name='Manager').exists())

        response = self.client.delete(f'/api/groups/manager/users/{self.user.pk}')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.user.groups.filter(name='Manager').exists())

        response = self.client.post(
            '/api/groups/delivery-crew/users',
            {'user_id': self.user.pk},
        )
        self.assertEqual(response.status_code, 201)

        response = self.client.delete(
            f'/api/groups/delivery-crew/users/{self.user.pk}'
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.user.groups.filter(name='Delivery crew').exists())

        response = self.client.delete('/api/groups/delivery-crew/users/9999')
        self.assertEqual(response.status_code, 404)

    def test_non_manager_cannot_manage_groups(self):
        self.client.force_authenticate(self.user)
        response = self.client.get('/api/groups/manager/users')
        self.assertEqual(response.status_code, 403)


class CartAndOrderEndpointTests(APITestCase):
    def setUp(self):
        self.manager_group = Group.objects.create(name='Manager')
        self.delivery_group = Group.objects.create(name='Delivery crew')
        self.manager = User.objects.create_user(username='manager', password='pass')
        self.manager.groups.add(self.manager_group)
        self.delivery_crew = User.objects.create_user(username='delivery', password='pass')
        self.delivery_crew.groups.add(self.delivery_group)
        self.customer = User.objects.create_user(username='customer', password='pass')
        self.other_customer = User.objects.create_user(username='other', password='pass')
        category = Category.objects.create(slug='mains', title='Mains')
        self.menu_item = MenuItem.objects.create(
            title='Pasta',
            price='12.50',
            featured=False,
            category=category,
        )

    def test_customer_cart_is_private_and_order_creation_transfers_items(self):
        self.client.force_authenticate(self.customer)

        response = self.client.post('/api/orders')
        self.assertEqual(response.status_code, 400)

        response = self.client.get('/api/cart/menu-items')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [])

        response = self.client.post(
            '/api/cart/menu-items',
            {'menuitem_id': self.menu_item.pk, 'quantity': 2},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['price'], '25.00')

        response = self.client.post(
            '/api/cart/menu-items',
            {'menuitem': self.menu_item.pk, 'quantity': 1},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['quantity'], 3)
        self.assertEqual(Cart.objects.filter(user=self.customer).count(), 1)

        response = self.client.delete('/api/cart/menu-items')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Cart.objects.filter(user=self.customer).exists())

        self.client.post(
            '/api/cart/menu-items',
            {'menuitem': self.menu_item.pk, 'quantity': 3},
        )
        response = self.client.post('/api/orders')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['total'], '37.50')
        self.assertEqual(len(response.data['order_items']), 1)
        self.assertFalse(Cart.objects.filter(user=self.customer).exists())
        self.assertEqual(Order.objects.filter(user=self.customer).count(), 1)

        response = self.client.get('/api/orders')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)

        response = self.client.get(f"/api/orders/{response.data['results'][0]['id']}")
        self.assertEqual(response.status_code, 200)

        self.client.force_authenticate(self.other_customer)
        response = self.client.get(f"/api/orders/{Order.objects.get(user=self.customer).pk}")
        self.assertEqual(response.status_code, 404)

    def test_manager_and_delivery_crew_order_permissions(self):
        self.client.force_authenticate(self.customer)
        self.client.post(
            '/api/cart/menu-items',
            {'menuitem': self.menu_item.pk, 'quantity': 1},
        )
        response = self.client.post('/api/orders')
        order_id = response.data['id']

        self.client.force_authenticate(self.manager)
        response = self.client.put(
            f'/api/orders/{order_id}',
            {'delivery_crew': self.delivery_crew.pk, 'status': True},
        )
        self.assertEqual(response.status_code, 200)

        response = self.client.patch(f'/api/orders/{order_id}', {'status': False})
        self.assertEqual(response.status_code, 200)
        response = self.client.patch(f'/api/orders/{order_id}', {'status': True})
        self.assertEqual(response.status_code, 200)

        response = self.client.get('/api/orders?status=1&ordering=total')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)

        self.client.force_authenticate(self.delivery_crew)
        response = self.client.get('/api/orders')
        self.assertEqual(response.data['count'], 1)

        response = self.client.patch(
            f'/api/orders/{order_id}',
            {'status': False, 'total': '0.00'},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(str(Order.objects.get(pk=order_id).total), '12.50')

        response = self.client.patch(
            f'/api/orders/{order_id}',
            {'status': False},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['status'])

        response = self.client.put(
            f'/api/orders/{order_id}',
            {'status': True},
        )
        self.assertEqual(response.status_code, 403)

        self.client.force_authenticate(self.manager)
        response = self.client.delete(f'/api/orders/{order_id}')
        self.assertEqual(response.status_code, 204)


class ThrottlingEndpointTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_anonymous_requests_are_throttled(self):
        responses = [
            self.client.get('/api/ratings')
            for _ in range(11)
        ]
        self.assertEqual(responses[0].status_code, 200)
        self.assertEqual(responses[9].status_code, 200)
        self.assertEqual(responses[10].status_code, 429)

    def test_authenticated_requests_are_throttled(self):
        user = User.objects.create_user(username='limited-user', password='pass')
        self.client.force_authenticate(user)

        responses = [
            self.client.get('/api/menu-items')
            for _ in range(101)
        ]
        self.assertEqual(responses[0].status_code, 200)
        self.assertEqual(responses[99].status_code, 200)
        self.assertEqual(responses[100].status_code, 429)
