from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib.auth.models import Group, User
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import filters, generics, serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated, SAFE_METHODS
from rest_framework.response import Response

from .models import Cart, Category, MenuItem, Order, OrderItem, Rating
from .pagination import StandardResultsSetPagination
from .serializers import (
    CartAddSerializer,
    CartItemSerializer,
    CategorySerializer,
    DeliveryCrewOrderStatusSerializer,
    GroupAssignmentSerializer,
    MenuItemSerializer,
    OrderSerializer,
    RatingSerializer,
    UserSummarySerializer,
)


MANAGER_GROUP = 'Manager'
DELIVERY_CREW_GROUP = 'Delivery crew'


def user_is_in_group(user, group_name):
    return user.groups.filter(name=group_name).exists()


class IsAuthenticatedManagerOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.method in SAFE_METHODS:
            return True
        return user_is_in_group(request.user, MANAGER_GROUP)


class IsManager(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and user_is_in_group(request.user, MANAGER_GROUP)
        )


class IsCustomer(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and not user_is_in_group(request.user, MANAGER_GROUP)
            and not user_is_in_group(request.user, DELIVERY_CREW_GROUP)
        )


class OrderCollectionPermission(BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.method in SAFE_METHODS:
            return True
        return request.method == 'POST' and IsCustomer().has_permission(request, view)


class OrderDetailPermission(BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.method in SAFE_METHODS:
            return True
        if user_is_in_group(request.user, MANAGER_GROUP):
            return request.method in ('PUT', 'PATCH', 'DELETE')
        return (
            request.method == 'PATCH'
            and user_is_in_group(request.user, DELIVERY_CREW_GROUP)
        )


class MenuItemsView(generics.ListCreateAPIView):
    serializer_class = MenuItemSerializer
    permission_classes = [IsAuthenticatedManagerOrReadOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['title', 'category__title']
    ordering_fields = ['id', 'title', 'price', 'featured', 'category__title']
    ordering = ['id']

    def get_queryset(self):
        queryset = MenuItem.objects.select_related('category').all()
        category_slug = self.request.query_params.get('category')
        if category_slug:
            queryset = queryset.filter(category__slug=category_slug)

        featured = self.request.query_params.get('featured')
        if featured is not None:
            value = featured.lower()
            if value not in ('true', 'false', '1', '0'):
                raise ValidationError({'featured': 'Use true, false, 1, or 0.'})
            queryset = queryset.filter(featured=value in ('true', '1'))

        min_price = self.request.query_params.get('min_price')
        max_price = self.request.query_params.get('max_price')
        try:
            if min_price is not None:
                min_price = Decimal(min_price)
            if max_price is not None:
                max_price = Decimal(max_price)
        except InvalidOperation:
            raise ValidationError({'price': 'Price filters must be decimal numbers.'})

        if any(
            value is not None and not value.is_finite()
            for value in (min_price, max_price)
        ):
            raise ValidationError({'price': 'Price filters must be finite numbers.'})
        if min_price is not None and max_price is not None and min_price > max_price:
            raise ValidationError({'price': 'min_price must not exceed max_price.'})
        if min_price is not None:
            queryset = queryset.filter(price__gte=min_price)
        if max_price is not None:
            queryset = queryset.filter(price__lte=max_price)
        return queryset


class MenuItemDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = MenuItem.objects.select_related('category').all()
    serializer_class = MenuItemSerializer
    permission_classes = [IsAuthenticatedManagerOrReadOnly]


class CategoriesView(generics.ListCreateAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [IsAuthenticatedManagerOrReadOnly]
    pagination_class = None


class GroupUsersView(generics.ListAPIView):
    permission_classes = [IsManager]
    serializer_class = UserSummarySerializer
    group_name = None
    pagination_class = None

    def get_queryset(self):
        return User.objects.filter(groups__name=self.group_name).order_by('id')

    def post(self, request, *args, **kwargs):
        serializer = GroupAssignmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data['user']
        group, _ = Group.objects.get_or_create(name=self.group_name)
        user.groups.add(group)
        return Response(UserSummarySerializer(user).data, status=201)


class GroupUserDetailView(generics.GenericAPIView):
    permission_classes = [IsManager]
    group_name = None

    def delete(self, request, user_id, *args, **kwargs):
        user = get_object_or_404(User, pk=user_id)
        group = Group.objects.filter(name=self.group_name).first()
        if group:
            user.groups.remove(group)
        return Response(status=200)


class CartView(generics.ListAPIView):
    serializer_class = CartItemSerializer
    permission_classes = [IsCustomer]
    pagination_class = None

    def get_queryset(self):
        return Cart.objects.filter(user=self.request.user).select_related('menuitem')

    def post(self, request, *args, **kwargs):
        input_serializer = CartAddSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        menuitem = input_serializer.validated_data['menuitem']
        quantity = input_serializer.validated_data['quantity']
        unit_price = menuitem.price

        with transaction.atomic():
            cart_item, created = Cart.objects.select_for_update().get_or_create(
                user=request.user,
                menuitem=menuitem,
                defaults={
                    'quantity': quantity,
                    'unit_price': unit_price,
                    'price': unit_price * quantity,
                },
            )
            updated_quantity = quantity if created else cart_item.quantity + quantity
            if (
                updated_quantity > 32767
                or unit_price * updated_quantity > Decimal('9999.99')
            ):
                raise ValidationError(
                    {'quantity': 'The resulting cart total exceeds the supported limit.'}
                )
            if not created:
                cart_item.quantity = updated_quantity
                cart_item.unit_price = unit_price
                cart_item.price = unit_price * cart_item.quantity
                cart_item.save(update_fields=['quantity', 'unit_price', 'price'])

        response_status = 201 if created else 200
        return Response(CartItemSerializer(cart_item).data, status=response_status)

    def delete(self, request, *args, **kwargs):
        Cart.objects.filter(user=request.user).delete()
        return Response(status=200)


class OrdersView(generics.ListAPIView):
    serializer_class = OrderSerializer
    permission_classes = [OrderCollectionPermission]
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['orderitem__menuitem__title']
    ordering_fields = ['id', 'date', 'total', 'status']
    ordering = ['-date', '-id']

    def get_queryset(self):
        queryset = Order.objects.select_related(
            'user',
            'delivery_crew',
        ).prefetch_related('orderitem_set__menuitem')
        user = self.request.user
        if not user_is_in_group(user, MANAGER_GROUP):
            if user_is_in_group(user, DELIVERY_CREW_GROUP):
                queryset = queryset.filter(delivery_crew=user)
            else:
                queryset = queryset.filter(user=user)

        status_filter = self.request.query_params.get('status')
        if status_filter is not None:
            value = status_filter.lower()
            if value not in ('true', 'false', '1', '0'):
                raise ValidationError({'status': 'Use true, false, 1, or 0.'})
            queryset = queryset.filter(status=value in ('true', '1'))

        delivery_crew = self.request.query_params.get('delivery_crew')
        if delivery_crew is not None:
            try:
                delivery_crew_id = int(delivery_crew)
                if delivery_crew_id < 1:
                    raise ValueError
            except ValueError:
                raise ValidationError({'delivery_crew': 'Enter a valid user ID.'})
            queryset = queryset.filter(delivery_crew_id=delivery_crew_id)

        order_date = self.request.query_params.get('date')
        if order_date is not None:
            try:
                date.fromisoformat(order_date)
            except ValueError:
                raise ValidationError({'date': 'Use YYYY-MM-DD format.'})
            queryset = queryset.filter(date=order_date)
        return queryset

    def post(self, request, *args, **kwargs):
        with transaction.atomic():
            cart_items = list(
                Cart.objects.select_for_update()
                .filter(user=request.user)
                .select_related('menuitem')
            )
            if not cart_items:
                return Response(
                    {'detail': 'Cannot create an order from an empty cart.'},
                    status=400,
                )

            total = sum((item.price for item in cart_items), Decimal('0.00'))
            if total > Decimal('9999.99'):
                raise ValidationError(
                    {'total': 'The order total exceeds the supported limit.'}
                )
            order = Order.objects.create(
                user=request.user,
                status=False,
                total=total,
                date=timezone.localdate(),
            )
            OrderItem.objects.bulk_create(
                [
                    OrderItem(
                        order=order,
                        menuitem=item.menuitem,
                        quantity=item.quantity,
                        unit_price=item.unit_price,
                        price=item.price,
                    )
                    for item in cart_items
                ]
            )
            Cart.objects.filter(user=request.user).delete()

        return Response(OrderSerializer(order).data, status=201)


class OrderDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = OrderSerializer
    permission_classes = [OrderDetailPermission]

    def get_queryset(self):
        queryset = Order.objects.select_related(
            'user',
            'delivery_crew',
        ).prefetch_related('orderitem_set__menuitem')
        user = self.request.user
        if user_is_in_group(user, MANAGER_GROUP):
            return queryset
        if user_is_in_group(user, DELIVERY_CREW_GROUP):
            return queryset.filter(delivery_crew=user)
        return queryset.filter(user=user)

    def get_serializer_class(self):
        user = self.request.user
        if (
            self.request.method == 'PATCH'
            and user_is_in_group(user, DELIVERY_CREW_GROUP)
            and not user_is_in_group(user, MANAGER_GROUP)
        ):
            return DeliveryCrewOrderStatusSerializer
        return self.serializer_class

    def partial_update(self, request, *args, **kwargs):
        if (
            user_is_in_group(request.user, DELIVERY_CREW_GROUP)
            and not user_is_in_group(request.user, MANAGER_GROUP)
        ):
            if (
                not hasattr(request.data, 'keys')
                or set(request.data.keys()) != {'status'}
            ):
                raise ValidationError(
                    {'detail': 'Delivery crew can only update status.'}
                )
        return super().partial_update(request, *args, **kwargs)


class RatingsView(generics.ListCreateAPIView):
    queryset = Rating.objects.all()
    serializer_class = RatingSerializer
    pagination_class = None

    def get_permissions(self):
        if self.request.method == 'GET':
            return []
        return [IsAuthenticated()]
