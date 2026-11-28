# -*- coding: utf-8 -*-
"""Common Indian first names and surnames used as decoys.

When a masked reading needs a name spoken, each word of the name is requested
from the voice service on its own, mixed in with several of these, so the
service cannot tell which word was the real one.
"""

EN = """
Aarav Aditi Aditya Ajay Akash Akhil Alok Amar Amit Amrita Anand Ananya Anil Anita Anjali Ankit
Anup Anuradha Aparna Arjun Arun Aruna Asha Ashok Ashwin Bhavna Chandra Deepa Deepak Dev Devika
Dinesh Divya Ganesh Gaurav Gauri Geeta Girish Gopal Harish Hema Indira Jaya Jyoti Kamal Kamala
Karan Kavita Kiran Kishore Krishna Lalita Lata Madhav Madhuri Mahesh Manish Manoj Meena Meera
Mohan Mukesh Naveen Neha Nikhil Nisha Nitin Padma Pankaj Pooja Prakash Pramod Pranav Prashant
Praveen Priya Rachna Raghav Rahul Raj Rajesh Rajiv Rakesh Ram Ramesh Rani Ravi Rekha Rohan Rohit
Sachin Sandeep Sangeeta Sanjay Santosh Sarita Satish Seema Shanti Sharad Shilpa Shiv Shobha
Shreya Shyam Smita Sneha Sonia Subhash Sudha Sudhir Suman Sunil Sunita Suresh Sushma Swati Tara
Uma Usha Varun Vijay Vikram Vinay Vinod Vivek Yash Yogesh
Acharya Agarwal Ahuja Arora Bajaj Banerjee Bansal Bhatia Bhatt Bose Chopra Chowdhury Das Desai
Deshpande Dutta Fernandes Gandhi Ghosh Gill Goyal Gupta Iyer Jain Jha Joshi Kapoor Kaur Khan
Khanna Kulkarni Kumar Mahajan Malhotra Mehta Menon Mishra Mukherjee Nair Naidu Pandey Patel
Patil Pillai Rao Reddy Roy Saxena Sen Shah Sharma Shetty Singh Sinha Srinivasan Subramanian
Thakur Tiwari Trivedi Varma Verma Yadav
""".split()

HI = """
आदित्य अजय अमित अनिल अनीता अंजलि अर्जुन अरुण आशा अशोक दीपक दिनेश दिव्या गणेश गौरव गीता गोपाल
हरीश जया ज्योति कमल कविता किरण कृष्ण लता महेश मनोज मीना मीरा मोहन मुकेश नेहा निशा पंकज पूजा
प्रकाश प्रवीण प्रिया राहुल राजेश राकेश राम रमेश रवि रेखा रोहित संजय संतोष सरिता सतीश सीमा
शांति श्याम सुधा सुमन सुनील सुनीता सुरेश उषा विजय विनोद विवेक योगेश
अग्रवाल बैनर्जी भट्ट चोपड़ा दास देसाई गांधी घोष गुप्ता अय्यर जैन झा जोशी कपूर खन्ना कुलकर्णी
कुमार मेहता मेनन मिश्रा नायर पांडे पटेल पाटिल राव रेड्डी रॉय सक्सेना शाह शर्मा शेट्टी सिंह
सिन्हा ठाकुर तिवारी त्रिवेदी वर्मा यादव
""".split()

LISTS = {"en": EN, "hi": HI}
