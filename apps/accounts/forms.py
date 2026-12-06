from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError


class LoginForm(forms.Form):
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={"autofocus": True, "placeholder": "Email address"}),
        label="Email",
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={"placeholder": "Password"}),
        label="Password",
    )
    remember_me = forms.BooleanField(required=False, label="Remember me")


class BusinessRegistrationForm(forms.Form):
    business_name = forms.CharField(
        max_length=255,
        label="Business Name",
        widget=forms.TextInput(attrs={"placeholder": "Your Business Name"}),
    )
    first_name = forms.CharField(
        max_length=150,
        label="First Name",
        widget=forms.TextInput(attrs={"placeholder": "First Name"}),
    )
    last_name = forms.CharField(
        max_length=150,
        label="Last Name",
        widget=forms.TextInput(attrs={"placeholder": "Last Name"}),
    )
    email = forms.EmailField(
        label="Email Address",
        widget=forms.EmailInput(attrs={"placeholder": "Email Address"}),
    )
    phone_number = forms.CharField(
        max_length=20,
        required=False,
        label="Phone Number",
        widget=forms.TextInput(attrs={"placeholder": "Phone Number (optional)"}),
    )
    password1 = forms.CharField(
        widget=forms.PasswordInput(attrs={"placeholder": "Password"}),
        label="Password",
    )
    password2 = forms.CharField(
        widget=forms.PasswordInput(attrs={"placeholder": "Confirm Password"}),
        label="Confirm Password",
    )
    accept_terms = forms.BooleanField(
        label="I accept the Terms of Service and Privacy Policy",
        error_messages={"required": "You must accept the Terms and Conditions to proceed."},
    )

    def clean_email(self):
        User = get_user_model()
        email = self.cleaned_data.get("email", "").strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("A user with that email already exists.")
        return email

    def clean_password2(self):
        User = get_user_model()
        password1 = self.cleaned_data.get("password1")
        password2 = self.cleaned_data.get("password2")
        if password1 and password2:
            if password1 != password2:
                raise ValidationError("Passwords do not match.")
            # Run Django's password validators against a dummy User instance
            dummy_user = User(
                email=self.data.get("email", ""),
                first_name=self.data.get("first_name", ""),
                last_name=self.data.get("last_name", ""),
            )
            try:
                validate_password(password2, user=dummy_user)
            except ValidationError as e:
                raise ValidationError(e.messages)
        return password2

    def clean(self):
        cleaned_data = super().clean()
        # Additional cross-field validation can go here if needed
        return cleaned_data


class PasswordResetRequestForm(forms.Form):
    """
    Email field for requesting a password reset.
    By design, never reveals whether the email exists in the system.
    """
    email = forms.EmailField(
        label="Email Address",
        widget=forms.EmailInput(attrs={"placeholder": "Enter your email address"}),
    )



class UserProfileForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ["first_name", "last_name", "phone_number", "profile_image"]
        widgets = {
            "first_name": forms.TextInput(attrs={"class": "form-control", "placeholder": "First Name"}),
            "last_name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Last Name"}),
            "phone_number": forms.TextInput(attrs={"class": "form-control", "placeholder": "Phone Number"}),
            "profile_image": forms.FileInput(attrs={"class": "form-control"}),
        }
